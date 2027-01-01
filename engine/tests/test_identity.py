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
    BookRowIdentityMatcher,
    ReadIdentityIndex,
    book_catalog_title_identity_key,
    book_identity,
    book_identity_match_index,
    book_identity_matches,
    book_openlibrary_work_id,
    book_row_exact_and_prefix_match_keys,
    book_row_identity_match_keys,
    normalize_key,
    read_metadata_identity_hash,
)
from afterword_engine.main import recommendation_list
from afterword_engine.scoring import score_all
from identity_fixtures import (
    ALTERNATE_EDITION_FIXTURES,
    COAUTHOR_FIXTURES,
    NEIGHBORING_SERIES_INSTALLMENT_FIXTURES,
    SHARED_TRANSLATION_ISBN13,
    VERIFIED_DUNE_WORK_ID,
    VERIFIED_GOOD_OMENS_WORK_ID,
    make_verified_and_stale_work_id_rows,
)


def test_read_identity_matches_precomputed_keys_with_unknown_author_fallback():
    reads = [
        {"title": "Dune", "author": "Frank Herbert"},
        {"title": "A Book Without Attribution", "author": "Unknown author"},
    ]
    strict_index = ReadIdentityIndex.from_reads(reads)
    assert not strict_index.unknown_author_title_keys
    assert not strict_index.unknown_author_exact_title_keys
    for candidate, expected in [
        ({"title": "Dune: A Novel", "author": "Frank Herbert"}, True),
        ({"title": "Dune: Messiah", "author": "Frank Herbert"}, False),
        ({"title": "A Book Without Attribution", "author": "Example Author"}, False),
        ({"title": "A Book Without Attribution", "author": ""}, True),
    ]:
        keys = book_row_exact_and_prefix_match_keys(candidate)
        assert strict_index.matches(candidate) is expected
        assert strict_index.matches(candidate, candidate_keys=keys) is expected

    wildcard_index = ReadIdentityIndex.from_reads(
        reads,
        allow_unknown_author_read_title_wildcards=True,
    )
    for candidate, expected in [
        ({"title": "Dune: A Novel", "author": "Frank Herbert"}, True),
        ({"title": "Dune: Messiah", "author": "Frank Herbert"}, False),
        ({"title": "A Book Without Attribution", "author": "Example Author"}, True),
    ]:
        keys = book_row_exact_and_prefix_match_keys(candidate)
        assert wildcard_index.matches(candidate) is expected
        assert wildcard_index.matches(candidate, candidate_keys=keys) is expected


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
    assert {(item["title"], item["status"]) for item in visible_all if item["title"] == "Already Read"} == set()
    assert [item["title"] for item in recommendation_list(status="saved")] == []
    assert [item["title"] for item in recommendation_list(status="imported")] == []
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
    named_candidate_id = add_candidate("The Unnamed Book", "A Cataloged Writer")
    authorless_candidate_id = add_candidate("The Unnamed Book", "")
    with transaction() as con:
        con.executemany(
            "UPDATE candidate_quality SET quality_status='accepted' WHERE candidate_id=?",
            [(named_candidate_id,), (authorless_candidate_id,)],
        )

    visible_ids = {item["id"] for item in recommendation_list(status="recommended", limit=None)}

    assert named_candidate_id in visible_ids
    assert authorless_candidate_id not in visible_ids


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
    strict_index = ReadIdentityIndex.from_reads([
        {"title": "Title Collision", "author": read_author},
    ])
    assert not strict_index.unknown_author_title_keys
    assert not strict_index.unknown_author_exact_title_keys
    assert not strict_index.matches({"title": "Title Collision", "author": "Known Author"})
    assert strict_index.matches({"title": "Title Collision", "author": ""})

    wildcard_index = ReadIdentityIndex.from_reads(
        [{"title": "Title Collision", "author": read_author}],
        allow_unknown_author_read_title_wildcards=True,
    )
    assert wildcard_index.matches({"title": "Title Collision", "author": "Known Author"})
    assert not wildcard_index.matches({"title": "A Different Title", "author": "Known Author"})


def test_scoring_filters_known_read_with_missing_author_before_embedding(database):
    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected'")
        con.execute(
            "INSERT INTO reads(title,author,rating,source) VALUES(?,?,4,'test')",
            ("Known Work Without Read Author", "Unknown author"),
        )
    named_candidate_id = add_candidate(
        "Known Work Without Read Author",
        "Catalog Author",
        status="new",
    )
    authorless_candidate_id = add_candidate(
        "Known Work Without Read Author",
        "",
        status="new",
    )
    with transaction() as con:
        con.executemany(
            "UPDATE candidate_quality SET quality_status='accepted' WHERE candidate_id=?",
            [(named_candidate_id,), (authorless_candidate_id,)],
        )

    class FakeEmbedder:
        name, model = "test", "missing-author-filter"

        def __init__(self):
            self.texts = []

        async def embed(self, texts):
            self.texts.extend(texts)
            return [[1.0, 0.0] for _ in texts]

    embedder = FakeEmbedder()

    assert asyncio.run(score_all(embedder=embedder)) == 1
    assert any(
        "Known Work Without Read Author" in text and "Catalog Author" in text
        for text in embedder.texts
    )
    with transaction() as con:
        statuses = {
            row["id"]: row["status"]
            for row in con.execute(
                "SELECT id, status FROM candidates WHERE id IN (?,?)",
                (named_candidate_id, authorless_candidate_id),
            ).fetchall()
        }
    assert statuses[named_candidate_id] == "recommended"
    assert statuses[authorless_candidate_id] == "new"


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
        q_status = con.execute(
            "SELECT quality_status FROM candidate_quality WHERE candidate_id=?", (alias_cid,)
        ).fetchone()["quality_status"]
    assert deduped >= 1
    assert status == "hidden"
    assert q_status == "accepted"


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
    assert statuses[shortlisted_dup_id] == "hidden"
    assert statuses[high_id] == "recommended"
    assert statuses[low_id] == "hidden"
    assert quality_rows[shortlisted_dup_id]["quality_status"] == "accepted"
    assert json.loads(quality_rows[shortlisted_dup_id]["flags_json"]) == ["shortlisted_overlap"]
    assert quality_rows[low_id]["quality_status"] == "accepted"
    assert json.loads(quality_rows[low_id]["flags_json"]) == ["duplicate_identity"]
    assert quality_rows[high_id]["quality_status"] == "accepted"
    # Hidden catalog duplicates must not appear in user Decision Archive.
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
        coauthor_cid: "hidden",
        subtitle_cid: "hidden",
        repeated_series_cid: "hidden",
        word_series_cid: "hidden",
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
        gunslinger_cid: "hidden",
        drawing_cid: "recommended",
    }


def test_book_author_display_map_strips_role_notes_splits_coauthors_and_skips_placeholders():
    from afterword_engine.identity import (
        book_author_display_map,
        book_author_identity_keys,
        book_row_author_display_map,
    )

    assert book_author_display_map(
        "Neil Gaiman (Goodreads Author) & Terry Pratchett (Author)"
    ) == {
        "neil gaiman": "Neil Gaiman",
        "terry pratchett": "Terry Pratchett",
    }
    assert book_author_display_map("N. K. Jemisin (Goodreads Author)") == {
        "nk jemisin": "N. K. Jemisin",
    }
    assert book_author_display_map("Kurt Vonnegut, Jr. (Author)") == {
        "kurt vonnegut": "Kurt Vonnegut",
    }
    assert book_author_display_map("Atkinson, Kate") == {
        "kate atkinson": "Atkinson, Kate",
    }
    assert book_author_display_map("Le Guin, Ursula K.") == {
        "ursula k le guin": "Le Guin, Ursula K.",
    }
    from afterword_engine.identity import _folded_author_identity_keys_uncached

    assert _folded_author_identity_keys_uncached("Atkinson, Kate") == {"kate atkinson"}
    assert _folded_author_identity_keys_uncached("Le Guin, Ursula K.") == {
        "ursula k le guin"
    }
    assert book_author_display_map("", "Unknown author", "Various", "Anonymous") == {}
    assert book_row_author_display_map(
        {
            "author": "Amal El-Mohtar (Goodreads Author)",
            "additional_authors": "Max Gladstone (Author), Unknown author",
        }
    ) == {
        "amal el mohtar": "Amal El-Mohtar",
        "max gladstone": "Max Gladstone",
    }

    # Cached contributor helpers still return independent mutable collections.
    mutated_keys = book_author_identity_keys("Neil Gaiman & Terry Pratchett")
    mutated_keys.add("injected")
    assert book_author_identity_keys("Neil Gaiman & Terry Pratchett") == {
        "neil gaiman",
        "terry pratchett",
    }
    mutated_map = book_author_display_map("Neil Gaiman & Terry Pratchett")
    mutated_map["injected"] = "Injected"
    assert book_author_display_map("Neil Gaiman & Terry Pratchett") == {
        "neil gaiman": "Neil Gaiman",
        "terry pratchett": "Terry Pratchett",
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
    assert not lookup.matches(drawing)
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


def test_author_and_row_key_helpers_return_independent_mutable_sets():
    from afterword_engine.identity import book_author_identity_keys

    authors = book_author_identity_keys("Neil Gaiman", "Terry Pratchett")
    authors.clear()
    assert book_author_identity_keys("Neil Gaiman", "Terry Pratchett") == {
        "neil gaiman",
        "terry pratchett",
    }

    row = {
        "title": "The Left Hand of Darkness: An Anniversary Tale",
        "author": "Ursula K. Le Guin",
        "isbn13": "9780441478125",
    }
    exact_keys, prefix_keys = book_row_exact_and_prefix_match_keys(row)
    expected_exact = set(exact_keys)
    expected_prefix = set(prefix_keys)
    exact_keys.clear()
    prefix_keys.clear()
    assert book_row_exact_and_prefix_match_keys(row) == (expected_exact, expected_prefix)


def test_single_pass_matching_parity_across_exact_prefix_unknown_and_coauthor_cases():
    from afterword_engine.identity import (
        AsymmetricIdentityLookup,
        book_rows_match_asymmetrically,
    )

    reads = [
        {"title": "Piranesi", "author": "Susanna Clarke", "isbn": "9781635575637"},
        {
            "title": "The Left Hand of Darkness: The Winter Planet",
            "author": "Ursula K. Le Guin",
        },
        {"title": "The Dark Tower: The Gunslinger", "author": "Stephen King"},
        {"title": "Heartstopper (Heartstopper, #2)", "author": "Alice Oseman"},
        {
            "title": "This Is How You Lose the Time War: The Letters",
            "author": "Amal El-Mohtar",
            "additional_authors": "Max Gladstone",
        },
        {"title": "Mystery Without Attribution", "author": "Unknown author"},
        {"title": "Blank Attribution Chronicle", "author": ""},
        {"title": "Anthology Collection", "author": "Various"},
        {
            "title": "Catalog Verified Work",
            "author": "Catalog Writer",
            "openlibrary_work_id": "/works/OL424242W",
        },
    ]
    read_index = ReadIdentityIndex.from_reads(reads)
    shelf_lookup = AsymmetricIdentityLookup.from_rows(reads)

    cases = [
        # Exact, suffix, genre/edition subtitle, ISBN-10/13, and work-ID parity
        ({"title": "Piranesi: A Novel (Unabridged)", "author": "Susanna Clarke"}, True, True),
        ({"title": "Completely Different", "author": "Someone Else", "isbn10": "163557563X"}, True, True),
        (
            {
                "title": "Unverified Bag Collision",
                "author": "Someone Else",
                "quality_isbn13": "9781635575637",
                "quality_isbn_verified": 0,
                "quality_status": "accepted",
                "quality_audit_version": "candidate-quality-v6",
            },
            False,
            False,
        ),
        (
            {
                "title": "Translated Title",
                "author": "Catalog Writer",
                "source_url": "https://openlibrary.org/works/OL424242W",
            },
            True,
            True,
        ),
        (
            {
                "title": "Edition Only URL",
                "author": "Other Writer",
                "source_url": "https://openlibrary.org/books/OL424242M",
            },
            False,
            False,
        ),
        # Prefix vs sequel/volume separation
        ({"title": "The Left Hand of Darkness", "author": "Ursula K Le Guin"}, True, True),
        (
            {"title": "The Dark Tower: The Drawing of the Three", "author": "Stephen King"},
            False,
            False,
        ),
        ({"title": "Heartstopper", "author": "Alice Oseman"}, False, False),
        ({"title": "Heartstopper (Vol. 2)", "author": "Alice Oseman"}, True, True),
        # Co-author asymmetry and full-contributor prefix guardrails
        (
            {
                "title": "This Is How You Lose the Time War: The Letters",
                "author": "Max Gladstone",
            },
            True,
            True,
        ),
        (
            {
                "title": "This Is How You Lose the Time War",
                "author": "Max Gladstone & Amal El-Mohtar",
            },
            True,
            True,
        ),
        (
            {
                "title": "This Is How You Lose the Time War: A Companion Guide",
                "author": "Max Gladstone",
            },
            False,
            False,
        ),
        # Unknown-author fallback vs non-author placeholders
        # Default strict mode does not match authorless reads against named-author candidates.
        ({"title": "Mystery Without Attribution", "author": "Discovered Author"}, False, False),
        ({"title": "Blank Attribution Chronicle: A Novel", "author": "Discovered Author"}, False, False),
        ({"title": "Mystery Without Attribution", "author": ""}, True, False),
        ({"title": "Piranesi", "author": "Unknown author"}, True, False),
        ({"title": "Piranesi", "author": ""}, True, False),
        ({"title": "Piranesi", "author": "Various"}, False, False),
        ({"title": "Anthology Collection", "author": "Discovered Author"}, False, False),
        ({"title": "Mystery Without Attribution", "author": "III"}, False, False),
    ]

    for candidate, expected_read_match, expected_asymmetric_match in cases:
        candidate_keys = book_row_exact_and_prefix_match_keys(candidate)
        assert read_index.matches(candidate) is expected_read_match, candidate
        assert (
            read_index.matches(candidate, candidate_keys=candidate_keys)
            is expected_read_match
        ), candidate
        assert shelf_lookup.matches(candidate) is expected_asymmetric_match, candidate
        assert (
            shelf_lookup.matches(candidate, candidate_keys=candidate_keys)
            is expected_asymmetric_match
        ), candidate
        assert (
            any(book_rows_match_asymmetrically(read, candidate) for read in reads)
            is expected_asymmetric_match
        ), candidate

    wildcard_read_index = ReadIdentityIndex.from_reads(
        reads,
        allow_unknown_author_read_title_wildcards=True,
    )
    for candidate in (
        {"title": "Mystery Without Attribution", "author": "Discovered Author"},
        {"title": "Blank Attribution Chronicle: A Novel", "author": "Discovered Author"},
    ):
        candidate_keys = book_row_exact_and_prefix_match_keys(candidate)
        assert wildcard_read_index.matches(candidate) is True, candidate
        assert wildcard_read_index.matches(candidate, candidate_keys=candidate_keys) is True, candidate


def test_read_identity_matches_skips_title_fallback_when_no_unknown_author_reads(
    monkeypatch,
):
    from afterword_engine import identity as identity_mod

    index = ReadIdentityIndex.from_reads(
        [{"title": "Dune", "author": "Frank Herbert"}]
    )
    assert not index.unknown_author_title_keys

    candidate = {
        "title": "The Left Hand of Darkness: An Unread Edition",
        "author": "Ursula K. Le Guin",
    }
    candidate_keys = book_row_exact_and_prefix_match_keys(candidate)

    title_split_calls = 0
    orig_readonly = identity_mod._split_title_keys_readonly

    def counting_readonly(value):
        nonlocal title_split_calls
        title_split_calls += 1
        return orig_readonly(value)

    monkeypatch.setattr(identity_mod, "_split_title_keys_readonly", counting_readonly)
    assert index.matches(candidate, candidate_keys=candidate_keys) is False
    assert title_split_calls == 0


def test_read_identity_disabling_unknown_author_read_title_wildcards():
    reads = [
        {"id": 1, "title": "Home", "author": "", "isbn": "9780374172541"},
        {"id": 2, "title": "Work Only", "author": "", "openlibrary_work_id": "OL777W"},
        {"id": 3, "title": "Piranesi", "author": "Susanna Clarke"},
        {
            "id": 4,
            "title": "This Is How You Lose the Time War",
            "author": "Amal El-Mohtar",
            "additional_authors": "Max Gladstone",
        },
    ]
    strict_index = ReadIdentityIndex.from_reads(
        reads,
        retain_rows=True,
    )
    assert not strict_index.unknown_author_title_keys
    assert not strict_index.unknown_author_exact_title_keys

    # Authorless reads do not match named-author candidates on title alone.
    for unrelated in (
        {"title": "Home", "author": "Marilynne Robinson"},
        {"title": "Home: A Novel", "author": "Toni Morrison"},
        {"title": "Work Only", "author": "Someone Else"},
    ):
        cand_keys = book_row_exact_and_prefix_match_keys(unrelated)
        assert strict_index.matches(unrelated) is False
        assert strict_index.matches(unrelated, candidate_keys=cand_keys) is False
        assert strict_index.matching_rows(unrelated) == []
        assert strict_index.matching_rows(unrelated, candidate_keys=cand_keys) == []

    # Authorless reads still match by verified ISBN, verified work ID, or authorless title.
    positive_cases = [
        ({"title": "Home", "author": "Marilynne Robinson", "isbn13": "9780374172541"}, 1),
        ({"title": "Work Only", "author": "Someone Else", "openlibrary_work_id": "OL777W"}, 2),
        ({"title": "Home", "author": ""}, 1),
        ({"title": "Home", "author": "Unknown author"}, 1),
        # Author-present exact, prefix, and co-author matching remain intact.
        ({"title": "Piranesi: Special Edition", "author": "Susanna Clarke"}, 3),
        ({"title": "This Is How You Lose the Time War", "author": "Max Gladstone"}, 4),
    ]
    for candidate, expected_read_id in positive_cases:
        cand_keys = book_row_exact_and_prefix_match_keys(candidate)
        assert strict_index.matches(candidate) is True, candidate
        assert strict_index.matches(candidate, candidate_keys=cand_keys) is True, candidate
        assert [r["id"] for r in strict_index.matching_rows(candidate)] == [expected_read_id]
        assert [
            r["id"] for r in strict_index.matching_rows(candidate, candidate_keys=cand_keys)
        ] == [expected_read_id]


def test_single_pass_per_row_parsing_across_serving_digest_scoring_and_quality(
    database, tmp_path, monkeypatch
):
    from afterword_engine import identity as identity_mod
    from afterword_engine import main as main_mod
    from afterword_engine import profiles
    from afterword_engine.quality import _dedupe_and_hide

    monkeypatch.setattr(settings, "backup_dir", str(tmp_path / "backups"))
    profiles.initialize_auth()

    with transaction() as con:
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM reads")
        con.execute("DELETE FROM goodreads_shelf_items")
        con.executemany(
            "INSERT INTO reads(title, author, additional_authors, rating, isbn, source) "
            "VALUES(?, ?, ?, 5, ?, 'goodreads_csv')",
            [
                ("Read Alpha: A Novel", "Author One", "Coauthor Two", "9780306406157"),
                ("Read Beta", "Author Three", "", ""),
            ],
        )
        con.executemany(
            "INSERT INTO goodreads_shelf_items(shelf, source, title, author) VALUES(?, 'goodreads_rss', ?, ?)",
            [
                ("currently-reading", "Shelf Reading Book", "Shelf Author One"),
                ("to-read", "Shelf Wanted Book", "Shelf Author Two"),
            ],
        )

    saved_id = add_candidate("Saved Book", "Saved Author", status="saved")
    imported_id = add_candidate("Imported Book", "Imported Author", status="imported")
    rec_one = add_candidate(
        "Candidate One: The First Horizon",
        "Writer One",
        status="recommended",
        score=91.0,
    )
    rec_two = add_candidate(
        "Shelf Wanted Book: An Expanded Tale",
        "Shelf Author Two",
        status="recommended",
        score=88.0,
    )
    rejected_id = add_candidate(
        "Rejected Candidate",
        "Writer Rejected",
        status="rejected",
        score=70.0,
    )
    with transaction() as con:
        for cid in (saved_id, imported_id, rec_one, rec_two, rejected_id):
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted', quality_score=0.9 "
                "WHERE candidate_id=?",
                (cid,),
            )
        con.execute(
            "INSERT INTO feedback(candidate_id, action) VALUES(?, 'reject')",
            (rejected_id,),
        )
        con.execute(
            "INSERT INTO notification_deliveries(period_key, channel, status, recipient, candidate_ids) "
            "VALUES('2026-W48', 'discord', 'sent', 'https://discord.com/api/webhooks/1/2', ?)",
            (json.dumps([rec_one]),),
        )

    row_parse_calls = 0
    orig_isbn_keys = identity_mod._isbn_match_keys

    def counting_isbn_keys(item):
        nonlocal row_parse_calls
        row_parse_calls += 1
        return orig_isbn_keys(item)

    monkeypatch.setattr(identity_mod, "_isbn_match_keys", counting_isbn_keys)

    # Cold overview: 2 reads + 1 suppressed shelf + 2 shortlist (saved/imported) + 3 non-shortlist candidates (rec_one, rec_two, rejected_id) = 8 row parses
    main_mod._READ_IDENTITY_CACHE.clear()
    row_parse_calls = 0
    payload = main_mod.overview_payload(recommendation_limit=24, decision_limit=24)
    assert len(payload["recommendations"]) == 4
    assert row_parse_calls == 8

    # Warm overview: read index cached (0 reads) + 1 suppressed shelf + 2 shortlist + 3 non-shortlist candidates = 6 row parses (1x per candidate)
    row_parse_calls = 0
    main_mod.overview_payload(recommendation_limit=24, decision_limit=24)
    assert row_parse_calls == 6

    # Warm recommendation_list: 1 suppressed shelf + 2 shortlist + 2 active non-shortlist candidates = 5 row parses
    row_parse_calls = 0
    recs = recommendation_list(limit=24, include_imported=True)
    assert len(recs) == 4
    assert row_parse_calls == 5

    # Warm digest_review: 1 suppressed shelf + 2 shortlist + 1 digest candidate = 4 row parses
    row_parse_calls = 0
    review = main_mod.digest_review(period="2026-W48")
    assert len(review["items"]) == 1
    assert row_parse_calls == 4

    # digest._candidate_rows: 2 reads + 1 suppressed shelf + 2 shortlist + 2 recommended = 7 row parses (1x per row)
    row_parse_calls = 0
    digest_selected = _candidate_rows(
        {"minimum_score": 80.0, "only_new": False, "maximum_books": 5},
        include_seen=True,
    )
    assert len(digest_selected) == 2
    assert row_parse_calls == 7

    # quality._dedupe_and_hide: 2 active + 2 reads + 2 shortlist + 1 suppressed shelf = 7 row parses (active reused across passes)
    row_parse_calls = 0
    with transaction() as con:
        _dedupe_and_hide(con)
    assert row_parse_calls == 7

    # score_all: 2 reads + 5 eligible candidates (saved, imported, 2 recommended, restorable rejected)
    # + 2 shelf items = 9 row parses (candidates reused across read + 2 shelf checks)
    class FakeEmbedder:
        name, model = "test", "single-pass-score"

        async def embed(self, texts):
            return [[1.0, 0.0] for _ in texts]

    row_parse_calls = 0
    assert asyncio.run(score_all(embedder=FakeEmbedder())) == 5
    assert row_parse_calls == 9


def test_book_row_author_identity_keys_readonly_reuses_normalized_identity_cache():
    from afterword_engine import identity as identity_mod

    identity_mod._cached_book_author_identity_keys.cache_clear()
    sample = {
        "author": "N. K. Jemisin (Goodreads Author)",
        "additional_authors": "Mac Walters, Jr.",
    }

    readonly_first = identity_mod.book_row_author_identity_keys_readonly(sample)
    readonly_second = identity_mod.book_row_author_identity_keys_readonly(sample)
    assert isinstance(readonly_first, frozenset)
    assert readonly_first is readonly_second
    assert readonly_first == frozenset({"nk jemisin", "mac walters"})
    assert identity_mod._cached_book_author_identity_keys.cache_info().hits >= 1

    mutable_copy = identity_mod.book_row_author_identity_keys(sample)
    assert isinstance(mutable_copy, set)
    assert mutable_copy == {"nk jemisin", "mac walters"}
    mutable_copy.add("mutated")
    assert "mutated" not in identity_mod.book_row_author_identity_keys_readonly(sample)


def test_csv_and_rss_imports_transition_shortlisted_variants_and_merge_reads_without_duplicates(
    database, monkeypatch
):
    from afterword_engine import ingestion, main
    from afterword_engine.ingestion import import_csv, import_goodreads_rss

    shirer = ALTERNATE_EDITION_FIXTURES["shirer_history"]
    piranesi = ALTERNATE_EDITION_FIXTURES["piranesi"]
    translation = ALTERNATE_EDITION_FIXTURES["isbn_translation"]
    good_omens = COAUTHOR_FIXTURES["good_omens"]
    dune_family = NEIGHBORING_SERIES_INSTALLMENT_FIXTURES["prefix_sequels_and_omnibuses"]
    work_fixtures = make_verified_and_stale_work_id_rows()

    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected'")
        con.execute("DELETE FROM reads")

    saved_subtitle = add_candidate(
        shirer["subtitled_candidate"]["title"],
        shirer["subtitled_candidate"]["author"],
        status="saved",
        score=88,
    )
    imported_coauthor = add_candidate(
        good_omens["secondary_only_candidate"]["title"],
        good_omens["secondary_only_candidate"]["author"],
        status="imported",
        score=85,
    )
    saved_isbn = add_candidate(
        translation["translated_candidate"]["title"],
        translation["translated_candidate"]["author"],
        status="saved",
        score=82,
    )
    saved_rss_variant = add_candidate(
        piranesi["unabridged_audio"]["title"],
        piranesi["unabridged_audio"]["author"],
        status="saved",
        score=91,
    )
    sequel_saved = add_candidate(
        dune_family["dune_messiah"]["title"],
        dune_family["dune_messiah"]["author"],
        status="saved",
        score=80,
    )
    omnibus_saved = add_candidate(
        dune_family["dune_omnibus"]["title"],
        dune_family["dune_omnibus"]["author"],
        status="saved",
        score=79,
    )
    solo_adaptation_saved = add_candidate(
        good_omens["solo_script_adaptation"]["title"],
        good_omens["solo_script_adaptation"]["author"],
        status="saved",
        score=77,
    )
    saved_unverified_v6_isbn = add_candidate(
        work_fixtures["unverified_v6_isbn_candidate"]["title"],
        work_fixtures["unverified_v6_isbn_candidate"]["author"],
        status="saved",
        score=76,
    )
    saved_decoupled_work = add_candidate(
        "Dune (Google Books Edition)",
        "F. Herbert",
        status="saved",
        score=86,
    )
    with transaction() as con:
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',isbn13=?,isbn_verified=1 "
            "WHERE candidate_id=?",
            (SHARED_TRANSLATION_ISBN13, saved_isbn),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',audit_version='candidate-quality-v6',"
            "isbn13=?,isbn_verified=0 WHERE candidate_id=?",
            (SHARED_TRANSLATION_ISBN13, saved_unverified_v6_isbn),
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',provider='google_books',"
            "work_id='gb-dune-vol',openlibrary_work_id=? "
            "WHERE candidate_id=?",
            (VERIFIED_DUNE_WORK_ID, saved_decoupled_work),
        )

    csv_payload = (
        "Title,Author,Additional Authors,My Rating,Date Read,Exclusive Shelf,ISBN13\n"
        f"{shirer['bare_read']['title']},{shirer['bare_read']['author']},,4,2026/02/10,read,=\"\"\n"
        f"{good_omens['structured_read']['title']},{good_omens['structured_read']['author']},"
        f"{good_omens['structured_read']['additional_authors']},4,2026/02/12,read,=\"{good_omens['structured_read']['isbn']}\"\n"
        f"{translation['foreign_read']['title']},{translation['foreign_read']['author']},,5,2026/02/14,read,=\"{SHARED_TRANSLATION_ISBN13}\"\n"
        f"{dune_family['dune']['title']},{dune_family['dune']['author']},,5,2026/02/15,read,=\"{dune_family['dune']['isbn']}\"\n"
    ).encode("utf-8")
    assert import_csv(csv_payload) == {"imported": 4, "source": "goodreads_csv"}

    with transaction() as con:
        con.execute(
            "UPDATE reads SET openlibrary_work_id=? WHERE title='Dune'",
            (VERIFIED_DUNE_WORK_ID,),
        )
        omens_read = dict(
            con.execute("SELECT * FROM reads WHERE title='Good Omens'").fetchone()
        )
        con.execute(
            "INSERT INTO read_metadata(read_id,verified_work_id,identity_provider,"
            "identity_provider_id,identity_hash,description) VALUES(?,?,?,?,?,?)",
            (
                omens_read["id"],
                VERIFIED_GOOD_OMENS_WORK_ID,
                "openlibrary",
                VERIFIED_GOOD_OMENS_WORK_ID,
                read_metadata_identity_hash(omens_read),
                "Verified Good Omens synopsis.",
            ),
        )

    reimport_csv = (
        "Title,Author,Additional Authors,My Rating,Date Read,Exclusive Shelf,ISBN13\n"
        "Good Omens (Unabridged),Neil Gaiman,Terry Pratchett,5,2026/03/01,read,=\"9780062695505\"\n"
    ).encode("utf-8")
    assert import_csv(reimport_csv) == {"imported": 1, "source": "goodreads_csv"}

    rss_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Piranesi</title>
        <author_name>Susanna Clarke</author_name>
        <user_rating>5</user_rating>
        <user_read_at>2026/03/05</user_read_at>
        <isbn13>9781635575637</isbn13>
      </item>
    </channel></rss>"""

    async def fake_fetch_bytes(_url: str, **_kwargs):
        return rss_xml, "application/rss+xml"

    monkeypatch.setattr(ingestion, "fetch_bytes", fake_fetch_bytes)
    assert (
        asyncio.run(
            import_goodreads_rss(
                "https://www.goodreads.com/review/list_rss/12345?shelf=read"
            )
        )
        == 1
    )

    with transaction() as con:
        cand_statuses = dict(
            con.execute(
                "SELECT id,status FROM candidates WHERE id IN (?,?,?,?,?,?,?,?,?)",
                (
                    saved_subtitle,
                    imported_coauthor,
                    saved_isbn,
                    saved_rss_variant,
                    saved_unverified_v6_isbn,
                    saved_decoupled_work,
                    sequel_saved,
                    omnibus_saved,
                    solo_adaptation_saved,
                ),
            ).fetchall()
        )
        all_reads = [
            dict(row)
            for row in con.execute(
                "SELECT id,title,author,rating,read_at,isbn FROM reads ORDER BY id"
            ).fetchall()
        ]
        surviving_meta = con.execute(
            "SELECT description FROM read_metadata WHERE read_id=?",
            (omens_read["id"],),
        ).fetchone()

    assert cand_statuses == {
        saved_subtitle: "read",
        imported_coauthor: "read",
        saved_isbn: "read",
        saved_rss_variant: "read",
        saved_unverified_v6_isbn: "saved",
        saved_decoupled_work: "saved",
        sequel_saved: "saved",
        omnibus_saved: "saved",
        solo_adaptation_saved: "saved",
    }
    assert len(all_reads) == 5
    updated_omens = next(item for item in all_reads if item["id"] == omens_read["id"])
    assert updated_omens["rating"] == 5.0
    assert updated_omens["read_at"] == "2026/03/01"
    assert updated_omens["isbn"] == good_omens["structured_read"]["isbn"]
    assert surviving_meta is not None
    assert surviving_meta["description"] == "Verified Good Omens synopsis."

    expected_visible_shortlist = {
        saved_unverified_v6_isbn,
        sequel_saved,
        omnibus_saved,
        solo_adaptation_saved,
    }
    shortlist_ids = {item["id"] for item in main.recommendation_list(status="saved")}
    assert shortlist_ids == expected_visible_shortlist

    from auth_helpers import authenticated_headers
    from fastapi.testclient import TestClient

    client = TestClient(main.app)
    headers = authenticated_headers()
    saved_res = client.get("/api/overview?view=saved", headers=headers)
    assert saved_res.status_code == 200
    saved_overview = saved_res.json()
    assert {item["id"] for item in saved_overview["recommendations"]} == expected_visible_shortlist
    assert saved_overview["counts"]["shortlist_candidates"] == len(expected_visible_shortlist)
    for scoped_query in ("", "?view=discover", "?view=decisions", "?view=settings", "?view=sources"):
        scoped_res = client.get(f"/api/overview{scoped_query}", headers=headers)
        assert scoped_res.status_code == 200
        assert scoped_res.json()["counts"]["shortlist_candidates"] == len(
            expected_visible_shortlist
        )


def test_mark_recommendation_read_transitions_sibling_shortlist_editions_and_merges_variant_read(
    database,
):
    from fastapi.testclient import TestClient
    from auth_helpers import authenticated_headers
    from afterword_engine import main

    time_war = COAUTHOR_FIXTURES["time_war"]

    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected'")
        con.execute("DELETE FROM reads")
        existing_read_id = con.execute(
            "INSERT INTO reads(title,author,additional_authors,rating,read_at,source) "
            "VALUES(?,?,?,?,?,?)",
            (
                time_war["structured_read"]["title"],
                time_war["structured_read"]["author"],
                time_war["structured_read"]["additional_authors"],
                3.0,
                "2025-01-10",
                "goodreads_csv",
            ),
        ).lastrowid

    clicked_edition = add_candidate(
        time_war["subtitled_ampersand_edition"]["title"],
        time_war["subtitled_ampersand_edition"]["author"],
        status="saved",
        score=89,
    )
    sibling_imported = add_candidate(
        time_war["comma_unabridged_edition"]["title"],
        time_war["comma_unabridged_edition"]["author"],
        status="imported",
        score=84,
    )
    distinct_sequel = add_candidate(
        time_war["solo_stage_adaptation"]["title"],
        time_war["solo_stage_adaptation"]["author"],
        status="saved",
        score=75,
    )

    client = TestClient(main.app)
    headers = authenticated_headers()
    res = client.post(
        f"/api/recommendations/{clicked_edition}/read",
        json={"rating": 5, "read_at": "2026-04-01"},
        headers=headers,
    )
    assert res.status_code == 200
    body = res.json()
    assert body["read_id"] == existing_read_id
    assert body["already_present"] is True
    assert body["transitioned_shortlist_ids"] == [sibling_imported]

    shortlist_res = client.get("/api/recommendations?status=saved", headers=headers)
    assert shortlist_res.status_code == 200
    assert [item["id"] for item in shortlist_res.json()] == [distinct_sequel]

    with transaction() as con:
        statuses = dict(
            con.execute(
                "SELECT id,status FROM candidates WHERE id IN (?,?,?)",
                (clicked_edition, sibling_imported, distinct_sequel),
            ).fetchall()
        )
        reads_count = con.execute("SELECT COUNT(*) FROM reads").fetchone()[0]
        updated_read = dict(
            con.execute("SELECT * FROM reads WHERE id=?", (existing_read_id,)).fetchone()
        )

    assert statuses == {
        clicked_edition: "read",
        sibling_imported: "read",
        distinct_sequel: "saved",
    }
    assert reads_count == 1
    assert updated_read["rating"] == 5.0
    assert updated_read["read_at"] == "2026-04-01"


def test_verified_and_stale_work_id_fixtures_govern_serving_shortlist_shelf_promotion_and_matcher(
    database,
):
    from types import SimpleNamespace
    from afterword_engine.ingestion import (
        delete_matching_goodreads_shelf_items_in_connection,
        load_verified_read_metadata_rows_in_connection,
        read_identity_rows_with_current_verified_work_ids,
    )

    work_fixtures = make_verified_and_stale_work_id_rows()
    dark_tower = NEIGHBORING_SERIES_INSTALLMENT_FIXTURES["article_subtitled"]
    gunslinger_editions = ALTERNATE_EDITION_FIXTURES["gunslinger_editions"]
    time_war = COAUTHOR_FIXTURES["time_war"]

    projected_memory_reads = read_identity_rows_with_current_verified_work_ids(
        [work_fixtures["verified_read"], work_fixtures["stale_read_current"]],
        work_fixtures["read_metadata_rows"],
    )
    matcher = BookRowIdentityMatcher.from_rows(projected_memory_reads)
    for candidate, expected in [
        (work_fixtures["matching_decoupled_candidate"], True),
        (work_fixtures["matching_publication_work_candidate"], True),
        (work_fixtures["stale_work_unrelated_candidate"], False),
        (work_fixtures["unverified_v6_isbn_candidate"], False),
    ]:
        tuple_keys = book_row_exact_and_prefix_match_keys(candidate)
        object_keys = SimpleNamespace(
            exact_keys=tuple_keys[0], prefix_keys=tuple_keys[1]
        )
        assert matcher.matches(candidate) is expected
        assert matcher.matches(candidate, candidate_keys=tuple_keys) is expected
        assert matcher.matches(candidate, candidate_keys=object_keys) is expected

    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected'")
        con.execute("DELETE FROM reads")
        con.execute("DELETE FROM goodreads_shelf_items")
        verified_read_id = con.execute(
            "INSERT INTO reads(title,author,isbn,rating,read_at,source) VALUES(?,?,?,?,?,?)",
            (
                work_fixtures["verified_read"]["title"],
                work_fixtures["verified_read"]["author"],
                work_fixtures["verified_read"]["isbn"],
                5.0,
                work_fixtures["verified_read"]["read_at"],
                "goodreads_csv",
            ),
        ).lastrowid
        stale_read_id = con.execute(
            "INSERT INTO reads(title,author,isbn,rating,read_at,source) VALUES(?,?,?,?,?,?)",
            (
                work_fixtures["stale_read_current"]["title"],
                work_fixtures["stale_read_current"]["author"],
                work_fixtures["stale_read_current"]["isbn"],
                4.0,
                work_fixtures["stale_read_current"]["read_at"],
                "goodreads_csv",
            ),
        ).lastrowid
        verified_db_row = dict(
            con.execute("SELECT * FROM reads WHERE id=?", (verified_read_id,)).fetchone()
        )
        con.executemany(
            "INSERT INTO read_metadata(read_id,verified_work_id,identity_provider,"
            "identity_provider_id,identity_hash) VALUES(?,?,?,?,?)",
            [
                (
                    verified_read_id,
                    work_fixtures["read_metadata_rows"][0]["verified_work_id"],
                    "openlibrary",
                    work_fixtures["read_metadata_rows"][0]["identity_provider_id"],
                    read_metadata_identity_hash(verified_db_row),
                ),
                (
                    stale_read_id,
                    work_fixtures["read_metadata_rows"][1]["verified_work_id"],
                    "openlibrary",
                    work_fixtures["read_metadata_rows"][1]["identity_provider_id"],
                    work_fixtures["read_metadata_rows"][1]["identity_hash"],
                ),
            ],
        )
        con.executemany(
            "INSERT INTO goodreads_shelf_items(shelf,source,title,author,additional_authors) "
            "VALUES(?,?,?,?,?)",
            [
                (
                    "to-read",
                    "goodreads_csv",
                    gunslinger_editions["unabridged"]["title"],
                    gunslinger_editions["unabridged"]["author"],
                    "",
                ),
                (
                    "to-read",
                    "goodreads_csv",
                    dark_tower["book_two"]["title"],
                    dark_tower["book_two"]["author"],
                    "",
                ),
                (
                    "currently-reading",
                    "goodreads_csv",
                    time_war["subtitled_ampersand_edition"]["title"],
                    time_war["subtitled_ampersand_edition"]["author"],
                    "",
                ),
                (
                    "currently-reading",
                    "goodreads_csv",
                    time_war["solo_stage_adaptation"]["title"],
                    time_war["solo_stage_adaptation"]["author"],
                    "",
                ),
            ],
        )

    decoupled_discover_cid = add_candidate(
        work_fixtures["matching_decoupled_candidate"]["title"],
        work_fixtures["matching_decoupled_candidate"]["author"],
        status="recommended",
        score=96,
    )
    decoupled_saved_cid = add_candidate(
        "Solenoid (Translated Paperback)",
        "Sean Cotter",
        status="saved",
        score=94,
    )
    stale_discover_cid = add_candidate(
        work_fixtures["stale_work_unrelated_candidate"]["title"],
        work_fixtures["stale_work_unrelated_candidate"]["author"],
        status="recommended",
        score=95,
    )
    stale_saved_cid = add_candidate(
        "The Lathe of Heaven",
        "Ursula K. Le Guin",
        status="saved",
        score=91,
    )
    with transaction() as con:
        for cid in (decoupled_discover_cid, decoupled_saved_cid):
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',provider='google_books',"
                "work_id=?,openlibrary_work_id=? WHERE candidate_id=?",
                (
                    f"gb-{cid}",
                    work_fixtures["read_metadata_rows"][0]["verified_work_id"],
                    cid,
                ),
            )
        for cid in (stale_discover_cid, stale_saved_cid):
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',provider='openlibrary',"
                "work_id=?,openlibrary_work_id=? WHERE candidate_id=?",
                (
                    work_fixtures["read_metadata_rows"][1]["verified_work_id"]
                    if cid == stale_discover_cid
                    else "/works/OL59869W",
                    work_fixtures["read_metadata_rows"][1]["verified_work_id"]
                    if cid == stale_discover_cid
                    else "/works/OL59869W",
                    cid,
                ),
            )
        second_stale_read_id = con.execute(
            "INSERT INTO reads(title,author,isbn,rating,read_at,source) VALUES(?,?,?,?,?,?)",
            ("Rocannon's World", "Ursula K. Le Guin", "9780441732951", 4.0, "2026-04-03", "goodreads_csv"),
        ).lastrowid
        con.execute(
            "INSERT INTO read_metadata(read_id,verified_work_id,identity_provider,"
            "identity_provider_id,identity_hash) VALUES(?,?,?,?,?)",
            (
                second_stale_read_id,
                "/works/OL59869W",
                "openlibrary",
                "/works/OL59869W",
                work_fixtures["read_metadata_rows"][1]["identity_hash"],
            ),
        )

    assert [item["id"] for item in recommendation_list(status="recommended", limit=None)] == [
        stale_discover_cid
    ]
    assert [item["id"] for item in recommendation_list(status="saved", limit=None)] == [
        stale_saved_cid
    ]
    assert [
        item["id"]
        for item in _candidate_rows({"minimum_score": 0, "maximum_books": 20, "only_new": False})
    ] == [stale_discover_cid]

    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source) VALUES(?,?,?,?,?)",
            (
                dark_tower["book_one"]["title"],
                dark_tower["book_one"]["author"],
                5.0,
                dark_tower["book_one"]["read_at"],
                "goodreads_csv",
            ),
        )
        reconciler = __import__(
            "afterword_engine.ingestion", fromlist=["ExistingReadReconciler"]
        ).ExistingReadReconciler(con)
        matched_pairs = reconciler.upsert_import_batch(
            [
                (
                    gunslinger_editions["unabridged"]["title"],
                    gunslinger_editions["unabridged"]["author"],
                    "",
                    5.0,
                    "2026-04-05",
                    None,
                    "goodreads_rss",
                ),
                (
                    time_war["subtitled_ampersand_edition"]["title"],
                    time_war["subtitled_ampersand_edition"]["author"],
                    "",
                    5.0,
                    "2026-04-06",
                    None,
                    "goodreads_rss",
                ),
            ]
        )
        delete_matching_goodreads_shelf_items_in_connection(
            con,
            [
                *reconciler.touched_rows(),
                *({"title": t, "author": a} for t, a in matched_pairs),
            ],
        )
        remaining_shelf_titles = [
            row["title"]
            for row in con.execute(
                "SELECT title FROM goodreads_shelf_items ORDER BY id"
            ).fetchall()
        ]
        loaded_meta = load_verified_read_metadata_rows_in_connection(con)
        assert len(loaded_meta) == 3

    assert remaining_shelf_titles == [
        dark_tower["book_two"]["title"],
        time_war["solo_stage_adaptation"]["title"],
    ]


def test_mark_read_and_rating_sync_coordinate_variant_exposure_attribution_and_historical_triage(
    database,
):
    from fastapi.testclient import TestClient
    from auth_helpers import authenticated_headers
    from afterword_engine import main
    from afterword_engine.database import row
    from afterword_engine.learning import create_recommendation_run

    piranesi = ALTERNATE_EDITION_FIXTURES["piranesi"]
    time_war = COAUTHOR_FIXTURES["time_war"]
    dark_tower = NEIGHBORING_SERIES_INSTALLMENT_FIXTURES["article_subtitled"]

    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected'")
        con.execute("DELETE FROM reads")

    served_piranesi = add_candidate(
        piranesi["base"]["title"],
        piranesi["base"]["author"],
        status="recommended",
        score=95,
    )
    unserved_piranesi_audio = add_candidate(
        piranesi["unabridged_audio"]["title"],
        piranesi["unabridged_audio"]["author"],
        status="imported",
        score=88,
    )
    served_sequel = add_candidate(
        dark_tower["book_two"]["title"],
        dark_tower["book_two"]["author"],
        status="recommended",
        score=93,
    )
    historical_primary = add_candidate(
        time_war["comma_unabridged_edition"]["title"],
        time_war["comma_unabridged_edition"]["author"],
        status="recommended",
        score=92,
    )
    historical_variant = add_candidate(
        time_war["subtitled_ampersand_edition"]["title"],
        time_war["subtitled_ampersand_edition"]["author"],
        status="saved",
        score=87,
    )
    with transaction() as con:
        con.executemany(
            "UPDATE candidate_quality SET quality_status='accepted' WHERE candidate_id=?",
            [
                (served_piranesi,),
                (unserved_piranesi_audio,),
                (served_sequel,),
                (historical_primary,),
                (historical_variant,),
            ],
        )

    run_id = create_recommendation_run(
        [
            {"id": served_piranesi, "score": 95},
            {"id": served_sequel, "score": 93},
            {"id": historical_primary, "score": 92},
        ]
    )
    with transaction() as con:
        con.execute(
            "UPDATE recommendation_impressions SET presented_at=?,visible_at=NULL WHERE run_id=?",
            ("2026-01-10T12:00:00+00:00", run_id),
        )

    client = TestClient(main.app)
    headers = authenticated_headers()

    mark_res = client.post(
        f"/api/recommendations/{unserved_piranesi_audio}/read",
        json={"rating": 5, "read_at": "2026-02-01"},
        headers=headers,
    )
    assert mark_res.status_code == 200
    piranesi_read_id = mark_res.json()["read_id"]
    piranesi_outcome = row(
        "SELECT o.read_id,o.label,o.label_kind,e.candidate_id,e.run_id "
        "FROM recommendation_outcomes o "
        "JOIN recommendation_events e ON e.id=o.event_id "
        "WHERE o.read_id=?",
        (piranesi_read_id,),
    )
    assert piranesi_outcome == {
        "read_id": piranesi_read_id,
        "label": 1.0,
        "label_kind": "rating_positive",
        "candidate_id": served_piranesi,
        "run_id": run_id,
    }

    hist_first = client.post(
        f"/api/recommendations/{historical_primary}/read",
        json={"historical": True, "rating": 4},
        headers=headers,
    )
    assert hist_first.status_code == 200
    hist_read_id = hist_first.json()["read_id"]
    assert hist_first.json()["read_at"] is None

    hist_second = client.post(
        f"/api/recommendations/{historical_variant}/read",
        json={"rating": 5},
        headers=headers,
    )
    assert hist_second.status_code == 200
    assert hist_second.json()["read_id"] == hist_read_id
    assert hist_second.json()["already_present"] is True
    assert hist_second.json()["read_at"] is None
    assert (
        row(
            "SELECT COUNT(*) AS count FROM recommendation_outcomes WHERE read_id=?",
            (hist_read_id,),
        )["count"]
        == 0
    )

    with transaction() as con:
        gunslinger_read_id = con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source) VALUES(?,?,?,?,?)",
            (
                dark_tower["book_one"]["title"],
                dark_tower["book_one"]["author"],
                None,
                "2026-02-15",
                "goodreads_csv",
            ),
        ).lastrowid
    put_res = client.put(
        f"/api/reading-history/{gunslinger_read_id}",
        json={"rating": 5},
        headers=headers,
    )
    assert put_res.status_code == 200
    assert (
        row(
            "SELECT COUNT(*) AS count FROM recommendation_outcomes WHERE read_id=?",
            (gunslinger_read_id,),
        )["count"]
        == 0
    )


def test_multi_tracker_variant_import_and_fractional_sub_one_ratings_reconcile_and_score(
    database,
):
    from afterword_engine.ingestion import import_csv

    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected'")
        con.execute("DELETE FROM reads")
        con.execute("DELETE FROM goodreads_shelf_items")
        piranesi_read_id = con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source) "
            "VALUES('Piranesi', 'Susanna Clarke', 0.5, '2026-01-10', 'goodreads_csv')"
        ).lastrowid
        con.executemany(
            "INSERT INTO goodreads_shelf_items(shelf, source, title, author) VALUES(?, ?, 'Piranesi', 'Susanna Clarke')",
            [
                ("to-read", "bookwyrm_csv"),
                ("to-read", "storygraph_csv"),
                ("currently-reading", "goodreads_rss"),
            ],
        )

    shortlist_variant_cid = add_candidate(
        "Piranesi (Unabridged)",
        "Susanna Clarke",
        status="saved",
        score=89,
    )
    eligible_cid = add_candidate(
        "The Starless Sea",
        "Erin Morgenstern",
        status="new",
        score=0,
    )
    with transaction() as con:
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted' WHERE candidate_id=?",
            (eligible_cid,),
        )

    class FractionalEmbedder:
        name, model = "test", "fractional-sub-one"

        async def embed(self, texts):
            return [[1.0, 0.25] for _ in texts]

    assert asyncio.run(score_all(embedder=FractionalEmbedder())) == 1

    bookwyrm_variant_csv = (
        "title,author_text,shelf_name,rating,finish_dates\n"
        "Piranesi (Unabridged),Susanna Clarke,read,4.25,2026-03-15\n"
    ).encode("utf-8")
    assert import_csv(bookwyrm_variant_csv) == {
        "imported": 1,
        "source": "bookwyrm_csv",
    }

    with transaction() as con:
        all_reads = [
            dict(row)
            for row in con.execute(
                "SELECT id, title, author, rating, read_at FROM reads"
            ).fetchall()
        ]
        shortlist_status = con.execute(
            "SELECT status FROM candidates WHERE id=?",
            (shortlist_variant_cid,),
        ).fetchone()["status"]
        remaining_shelves = [
            (row["source"], row["shelf"], row["title"])
            for row in con.execute(
                "SELECT source, shelf, title FROM goodreads_shelf_items ORDER BY source"
            ).fetchall()
        ]

    assert all_reads == [
        {
            "id": piranesi_read_id,
            "title": "Piranesi",
            "author": "Susanna Clarke",
            "rating": 4.25,
            "read_at": "2026-03-15",
        }
    ]
    assert shortlist_status == "read"
    assert remaining_shelves == [
        ("goodreads_rss", "currently-reading", "Piranesi"),
        ("storygraph_csv", "to-read", "Piranesi"),
    ]

    from afterword_engine.read_dates import read_recency_key

    assert read_recency_key({"id": 1, "read_at": "2024"}) < read_recency_key(
        {"id": 2, "read_at": "2024/06"}
    )
    assert read_recency_key({"id": 2, "read_at": "2024/06"})[:3] == read_recency_key(
        {"id": 2, "read_at": "2024-06-01"}
    )[:3]

    partial_older_csv = (
        "title,author_text,shelf_name,rating,finish_dates\n"
        "Piranesi: A Novel,Susanna Clarke,read,2.0,2026-02\n"
    ).encode("utf-8")
    assert import_csv(partial_older_csv) == {"imported": 1, "source": "bookwyrm_csv"}
    with transaction() as con:
        older_state = dict(
            con.execute(
                "SELECT rating, read_at FROM reads WHERE id=?",
                (piranesi_read_id,),
            ).fetchone()
        )
    assert older_state == {"rating": 4.25, "read_at": "2026-03-15"}

    partial_newer_csv = (
        "title,author_text,shelf_name,rating,finish_dates\n"
        "Piranesi: A Novel,Susanna Clarke,read,4.75,2026/06\n"
    ).encode("utf-8")
    assert import_csv(partial_newer_csv) == {"imported": 1, "source": "bookwyrm_csv"}
    with transaction() as con:
        newer_state = dict(
            con.execute(
                "SELECT rating, read_at FROM reads WHERE id=?",
                (piranesi_read_id,),
            ).fetchone()
        )
    assert newer_state == {"rating": 4.75, "read_at": "2026/06"}


def test_read_profile_variant_deduplication_rehydration_subset_and_leave_one_out():
    from afterword_engine.ranking import rank_candidates, rank_candidates_with_profile
    from afterword_engine.read_profile import (
        prepare_read_profile,
        rehydrate_read_profile_rows,
    )
    from identity_fixtures import COAUTHOR_FIXTURES, clone_fixture

    time_war = COAUTHOR_FIXTURES["time_war"]
    reads = [
        clone_fixture(
            time_war["structured_read"],
            id=1,
            rating=2.0,
            read_at="2024-02-01T09:00:00Z",
        ),
        clone_fixture(
            time_war["subtitled_ampersand_edition"],
            id=2,
            rating=5.0,
            read_at="2024-02-01T18:30:00Z",
        ),
        {
            "id": 3,
            "title": "Three Parts Dead",
            "author": "Max Gladstone",
            "rating": 4.5,
            "read_at": "2025-01-10",
        },
    ]
    read_vecs = [
        [1.0, 0.0, 0.0],
        [1.0, 0.0, 0.0],
        [0.0, 1.0, 0.0],
    ]
    slim_profile = prepare_read_profile(reads, read_vecs, retain_full_rows=False)
    assert slim_profile.size == 2
    assert slim_profile.history_read_ids == (2, 3)

    rehydrated = rehydrate_read_profile_rows(slim_profile, reads)
    assert [row["id"] for row in (rehydrated.history_rows or ())] == [2, 3]

    candidates = [
        clone_fixture(time_war["comma_unabridged_edition"], id=101),
        {
            "id": 102,
            "title": "Two Serpents Rise",
            "author": "Max Gladstone",
        },
    ]
    cand_vecs = [
        [1.0, 0.0, 0.0],
        [0.0, 1.0, 0.0],
    ]
    ranked_slim = rank_candidates_with_profile(
        slim_profile,
        candidates,
        cand_vecs,
        exclude_candidate_identity=True,
        publication_era=False,
    )
    ranked_wrapper = rank_candidates(
        reads,
        read_vecs,
        candidates,
        cand_vecs,
        exclude_candidate_identity=True,
        publication_era=False,
    )
    assert ranked_slim == ranked_wrapper
    assert (
        "Closest highly rated title: This Is How You Lose the Time War: The Letters of Red and Blue"
        not in ranked_slim[0]["explanation"]
    )

    sub_profile = slim_profile.subset([0], retain_full_rows=False)
    ranked_sub = rank_candidates_with_profile(
        sub_profile,
        [candidates[0]],
        [cand_vecs[0]],
        exclude_candidate_identity=True,
        publication_era=False,
    )
    assert ranked_sub[0]["score"] == 54.0


def test_cross_import_matching_partial_chronology_rss_isbn_repair_and_read_deletion_restoration(
    database, monkeypatch
):
    from auth_helpers import authenticated_headers
    from fastapi.testclient import TestClient
    from afterword_engine import ingestion, main
    from afterword_engine.ingestion import import_csv, import_goodreads_rss

    time_war = COAUTHOR_FIXTURES["time_war"]

    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected'")
        con.execute("DELETE FROM reads")

    saved_variant_cid = add_candidate(
        time_war["subtitled_ampersand_edition"]["title"],
        time_war["subtitled_ampersand_edition"]["author"],
        status="saved",
        score=91,
    )
    imported_coauthor_cid = add_candidate(
        "This Is How You Lose the Time War (Unabridged)",
        "Max Gladstone (Goodreads Author)",
        status="imported",
        score=87,
    )
    distinct_solo_cid = add_candidate(
        time_war["solo_stage_adaptation"]["title"],
        time_war["solo_stage_adaptation"]["author"],
        status="saved",
        score=78,
    )
    with transaction() as con:
        con.executemany(
            "UPDATE candidate_quality SET quality_status='accepted' WHERE candidate_id=?",
            [(saved_variant_cid,), (imported_coauthor_cid,), (distinct_solo_cid,)],
        )

    # 1) StoryGraph CSV with partial 4-digit year (#411) imports one read and transitions
    #    both saved and imported shortlist variants while keeping the solo adaptation.
    storygraph_year_csv = (
        "Title,Authors,Contributors,ISBN/UID,Read Status,Last Date Read,Dates Read,Star Rating\n"
        "This Is How You Lose the Time War,Amal El-Mohtar,Max Gladstone,9781534431003,read,2024,,3.5\n"
    ).encode("utf-8")
    assert import_csv(storygraph_year_csv) == {"imported": 1, "source": "storygraph_csv"}

    with transaction() as con:
        seeded = dict(con.execute("SELECT * FROM reads").fetchone())
        read_id = int(seeded["id"])
        con.execute(
            "UPDATE reads SET openlibrary_work_id='/works/OL20162799W' WHERE id=?",
            (read_id,),
        )
        seeded = dict(con.execute("SELECT * FROM reads WHERE id=?", (read_id,)).fetchone())
        con.execute(
            "INSERT INTO read_metadata("
            "read_id, verified_work_id, identity_provider, identity_provider_id, identity_hash, description"
            ") VALUES(?, '/works/OL20162799W', 'openlibrary', '9781534431003', ?, 'Verified Time War synopsis.')",
            (read_id, read_metadata_identity_hash(seeded)),
        )

    # 2) Cross-import BookWyrm partial YYYY-MM (#411) updates in place, whereas an older
    #    Goodreads CSV partial YYYY does not clobber the newer rating or completion month.
    bookwyrm_ym_csv = (
        "title,author_text,shelf_name,rating,finish_dates\n"
        "This Is How You Lose the Time War: The Letters,Amal El-Mohtar & Max Gladstone,read,4.5,2024-09\n"
    ).encode("utf-8")
    assert import_csv(bookwyrm_ym_csv) == {"imported": 1, "source": "bookwyrm_csv"}

    older_year_csv = (
        "Title,Author,Additional Authors,My Rating,Date Read,Exclusive Shelf,ISBN13\n"
        "This Is How You Lose the Time War (Unabridged),Amal El-Mohtar,Max Gladstone,2,2023,read,=\"\"\n"
    ).encode("utf-8")
    assert import_csv(older_year_csv) == {"imported": 1, "source": "goodreads_csv"}

    # 3) Goodreads RSS sync with 10-digit <isbn> (not explicit <isbn13>) updates rating/date
    #    on the variant row while preserving canonical ISBN-13 and verified read_metadata.
    rss_isbn10_payload = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>This Is How You Lose the Time War (Time War, #1)</title>
        <author_name>Amal El-Mohtar</author_name>
        <user_rating>5</user_rating>
        <user_read_at>2025/02/14</user_read_at>
        <isbn>1534430989</isbn>
      </item>
    </channel></rss>"""

    async def fake_rss_isbn10(_url: str, **_kwargs):
        return rss_isbn10_payload, "application/rss+xml"

    monkeypatch.setattr(ingestion, "fetch_bytes", fake_rss_isbn10)
    assert (
        asyncio.run(
            import_goodreads_rss(
                "https://www.goodreads.com/review/list_rss/12345?shelf=read"
            )
        )
        == 1
    )

    with transaction() as con:
        reads_after_rss = [dict(r) for r in con.execute("SELECT * FROM reads").fetchall()]
        meta_count_before_explicit = con.execute(
            "SELECT COUNT(*) FROM read_metadata WHERE read_id=?", (read_id,)
        ).fetchone()[0]
    assert len(reads_after_rss) == 1
    assert reads_after_rss[0]["id"] == read_id
    assert reads_after_rss[0]["rating"] == 5.0
    assert reads_after_rss[0]["read_at"] == "2025/02/14"
    assert reads_after_rss[0]["isbn"] == "9781534431003"
    assert reads_after_rss[0]["additional_authors"] == "Max Gladstone"
    assert meta_count_before_explicit == 1

    # Explicit changed <isbn13> on RSS updates ISBN and resets verified metadata linkage.
    rss_explicit_isbn13_payload = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>This Is How You Lose the Time War (Time War, #1)</title>
        <author_name>Amal El-Mohtar</author_name>
        <user_rating>5</user_rating>
        <user_read_at>2025/02/15</user_read_at>
        <isbn13>9781529405231</isbn13>
      </item>
    </channel></rss>"""

    async def fake_rss_explicit(_url: str, **_kwargs):
        return rss_explicit_isbn13_payload, "application/rss+xml"

    monkeypatch.setattr(ingestion, "fetch_bytes", fake_rss_explicit)
    assert (
        asyncio.run(
            import_goodreads_rss(
                "https://www.goodreads.com/review/list_rss/12345?shelf=read"
            )
        )
        == 1
    )
    with transaction() as con:
        after_explicit = dict(
            con.execute("SELECT isbn, openlibrary_work_id FROM reads WHERE id=?", (read_id,)).fetchone()
        )
        meta_after_explicit = con.execute(
            "SELECT COUNT(*) FROM read_metadata WHERE read_id=?", (read_id,)
        ).fetchone()[0]
    assert after_explicit == {"isbn": "9781529405231", "openlibrary_work_id": ""}
    assert meta_after_explicit == 0

    # 4) Deleting the reconciled read entry (#395) restores both variant-transitioned
    #    candidates to Shortlist (or Discover) while leaving distinct works intact.
    client = TestClient(main.app)
    headers = authenticated_headers()
    del_res = client.delete(
        f"/api/reading-history/{read_id}?target_status=shortlist",
        headers=headers,
    )
    assert del_res.status_code == 200
    del_body = del_res.json()
    assert set(del_body["updated_candidate_ids"]) == {
        saved_variant_cid,
        imported_coauthor_cid,
    }
    shortlist_after_delete = {
        item["id"] for item in main.recommendation_list(status="saved")
    }
    assert shortlist_after_delete == {
        saved_variant_cid,
        imported_coauthor_cid,
        distinct_solo_cid,
    }


def test_read_identity_index_suppresses_six_mononym_classics_and_falls_back_to_secondary_only_when_needed():
    from afterword_engine.identity import (
        book_author_display_map,
        book_author_identity_keys,
        book_row_author_display_map,
        book_row_author_identity_keys,
    )
    from afterword_engine.ingestion import _flip_last_first_author, _librarything_authors

    reads = [
        {"title": "The Odyssey", "author": "Homer", "additional_authors": "Emily Wilson (Translator)"},
        {"title": "The Aeneid", "author": "Virgil, Robert Fitzgerald (Translator)"},
        {"title": "Inferno", "author": "Dante"},
        {"title": "Metamorphoses", "author": "Ovid", "additional_authors": "Rolfe Humphries (Translator)"},
        {"title": "The Republic", "author": "Plato, Desmond Lee (Translator)"},
        {"title": "If Not, Winter", "author": "Sappho", "additional_authors": "Anne Carson (Translator)"},
    ]
    read_index = ReadIdentityIndex.from_reads(reads)

    mononym_candidates = [
        {"title": "The Odyssey", "author": "Homer, Robert Fagles (Translator), Ian McKellen (Narrator)"},
        {"title": "The Aeneid (Unabridged)", "author": "Virgil / Sarah Ruden (Translator), Simon Callow (Narrator)"},
        {"title": "Inferno", "author": "Dante, Allen Mandelbaum (Translator), Barry Moser (Illustrator)"},
        {"title": "Metamorphoses", "author": "Ovid, Stephanie McCarter (Translator)"},
        {"title": "The Republic", "author": "Plato, Robin Waterfield (Translator), Charlton Griffin (Narrator)"},
        {"title": "If Not, Winter", "author": "Sappho, Diane Rayor (Translator)"},
    ]
    for candidate in mononym_candidates:
        assert read_index.matches(candidate) is True, candidate

    # Primary mononym keys are retained while secondary translator/narrator/editor/illustrator credits are excluded.
    assert book_author_identity_keys("Homer, Emily Wilson (Translator)") == {"homer"}
    assert book_author_identity_keys("Homer, Ian McKellen (Narrator)") == {"homer"}
    assert book_row_author_identity_keys(
        {"author": "Homer", "additional_authors": "Emily Wilson (Translator), Bernard Knox (Introduction)"}
    ) == {"homer"}
    assert book_row_author_display_map(
        {"author": "Homer", "additional_authors": "Emily Wilson (Translator)"}
    ) == {"homer": "Homer"}

    # Role-stripped secondary credits are used ONLY when a work has no primary author.
    assert book_author_identity_keys("Emily Wilson (Editor)") == {"emily wilson"}
    assert book_row_author_identity_keys(
        {"author": "Anonymous", "additional_authors": "Seamus Heaney (Translator)"}
    ) == {"seamus heaney"}
    assert book_author_display_map("Ellen Datlow (Editor) & Terri Windling (Editor)") == {
        "ellen datlow": "Ellen Datlow",
        "terri windling": "Terri Windling",
    }

    # LibraryThing detaches role notes before comma inversion instead of placing (Translator) between given and surname.
    assert _flip_last_first_author("Wilson, Emily (Translator)") == "Emily Wilson (Translator)"
    assert _flip_last_first_author("Vonnegut, Kurt, Jr. (Author)") == "Kurt Vonnegut, Jr. (Author)"
    assert _librarything_authors(
        {"primary author": "Homer", "other authors": "Wilson, Emily (Translator)"}
    ) == ("Homer", "Emily Wilson (Translator)")
    assert _librarything_authors(
        {
            "primary author": "Homer",
            "other authors": "Wilson, Emily (Translator); McKellen, Ian (Narrator)",
        }
    ) == ("Homer", "Emily Wilson (Translator), Ian McKellen (Narrator)")

def test_fold_latin_part_uax15_cache_and_invariant_contracts():
    import unicodedata
    from afterword_engine import identity as identity_mod
    from afterword_engine.identity import book_identity, fold_latin_part, normalize_key

    identity_mod._cached_fold_latin_part.cache_clear()

    nfc_title = unicodedata.normalize("NFC", "Les Misérables — Édition intégrale")
    nfd_title = unicodedata.normalize("NFD", "Les Misérables — Édition intégrale")
    assert fold_latin_part(nfc_title) == "les miserables edition integrale"
    assert fold_latin_part(nfd_title) == "les miserables edition integrale"

    expected_pairs = [
        ("Stanisław Lem", "stanislaw lem"),
        ("Karel Čapek", "karel capek"),
        ("José Saramago", "jose saramago"),
        ("Karl Ove Knausgård", "karl ove knausgard"),
        ("Jo Nesbø", "jo nesbo"),
        ("Sjón", "sjon"),
        ("Þórbergur Þórðarson", "thorbergur thordarson"),
        ("Đorđe Balašević", "dorde balasevic"),
        ("Nguyễn Phan Quế Mai", "nguyen phan que mai"),
        ("Æon & Œuvre", "aeon oeuvre"),
        ("Paral·lel / ŀ / Ŀ", "paral lel l l"),
        ("Große Straße", "grosse strasse"),
        ("İhsan Oktay Anar & Yaşar Kemal & Nazım Hikmet", "ihsan oktay anar yasar kemal nazim hikmet"),
    ]
    for raw, expected in expected_pairs:
        assert fold_latin_part(raw) == expected

    # Cached helper reuses prior entries on repeated lookups.
    _ = fold_latin_part("Stanisław Lem")
    assert identity_mod._cached_fold_latin_part.cache_info().hits >= 1

    # Non-Latin scripts keep their own characters intact without corrupting combining marks.
    assert fold_latin_part("Война и мир") == "война и мир"
    assert fold_latin_part("バトル・ロワイアル") == "バトル ロワイアル"

    # Guardrails: book_identity and normalize_key remain untouched.
    assert book_identity("Les Misérables", "Stanisław Lem") == "les misérables\x1fstanisław lem"
    assert normalize_key("Les Misérables", "Stanisław Lem") == "les mis rables stanis aw lem"


def test_read_identity_index_suppresses_accented_mononym_and_role_tagged_reads_in_discover_and_digest(
    database,
):
    from afterword_engine import main as main_mod
    from afterword_engine.digest import _candidate_rows

    role_tags = (
        "Translator",
        "Narrator",
        "Editor",
        "Illustrator",
        "Introduction",
        "Foreword",
        "Afterword",
    )
    for role in role_tags:
        idx = ReadIdentityIndex.from_reads(
            [
                {
                    "title": f"Classic Work {role}",
                    "author": "Primary Creator",
                    "additional_authors": f"Shared Contributor ({role})",
                }
            ]
        )
        assert idx.matches(
            {
                "title": f"Classic Work {role}",
                "author": f"Primary Creator, Another Person ({role})",
            }
        )
        # Excluded role contributors must never match unrelated works as primary authors.
        assert not idx.matches(
            {
                "title": f"Classic Work {role}",
                "author": "Shared Contributor",
            }
        )

    # Inverted single-author names still do not collide on given name.
    inverted = ReadIdentityIndex.from_reads(
        [{"title": "Shared Title", "author": "Atkinson, Kate"}]
    )
    assert not inverted.matches({"title": "Shared Title", "author": "Morton, Kate"})

    with transaction() as con:
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM reads")
        con.executemany(
            "INSERT INTO reads(title, author, additional_authors, rating, source) "
            "VALUES(?, ?, ?, 5, 'goodreads_csv')",
            [
                ("Les Misérables", "Victor Hugo", ""),
                ("Solaris", "Stanisław Lem", "Bill Johnston (Translator)"),
                ("Blindness", "Jose Saramago", ""),
                ("The Odyssey", "Homer", "Emily Wilson"),
                ("The Blue Fox", "Sjón", "Victoria Cribb (Translator)"),
            ],
        )

    suppressed_specs = [
        ("Les Miserables", "Victor Hugo"),
        ("Solaris: A Novel", "Stanislaw Lem"),
        ("Blindness", "José Saramago, Giovanni Pontiero (Translator)"),
        ("The Odyssey", "Homer, Robert Fagles (Translator), Ian McKellen [Narrator]"),
        ("The Blue Fox", "Sjon"),
    ]
    kept_specs = [
        # Same translator as Solaris/Odyssey on unread works must remain visible!
        ("The Iliad", "Homer, Emily Wilson (Translator)"),
        ("Fiasco", "Stanislaw Lem"),
        ("The Gospel According to Jesus Christ", "José Saramago"),
    ]

    suppressed_ids = []
    for title, author in suppressed_specs:
        cid = add_candidate(title, author, status="recommended", score=92.0)
        suppressed_ids.append(cid)

    kept_ids = []
    for title, author in kept_specs:
        cid = add_candidate(title, author, status="recommended", score=90.0)
        kept_ids.append(cid)

    with transaction() as con:
        for cid in (*suppressed_ids, *kept_ids):
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted', quality_score=0.92 "
                "WHERE candidate_id=?",
                (cid,),
            )

    main_mod._READ_IDENTITY_CACHE.clear()
    discover_ids = {item["id"] for item in recommendation_list(status="recommended", limit=50)}
    digest_ids = {
        item["id"]
        for item in _candidate_rows(
            {"minimum_score": 80.0, "only_new": False, "maximum_books": 20},
            include_seen=True,
        )
    }

    assert discover_ids.isdisjoint(suppressed_ids)
    assert set(kept_ids).issubset(discover_ids)
    assert digest_ids.isdisjoint(suppressed_ids)
    assert set(kept_ids).issubset(digest_ids)


def test_unified_folded_role_filtered_matchers_across_all_identity_apis(database):
    from afterword_engine import identity as identity_mod
    from afterword_engine.database import connect
    from afterword_engine.identity import (
        AsymmetricIdentityLookup,
        WorkIdentityIndex,
        book_identity,
        book_identity_match_keys,
        book_identity_matches,
        book_row_exact_and_prefix_match_keys,
        book_rows_match_asymmetrically,
        normalize_key,
    )

    # Ten representative Latin diacritic, stroke, ligature, and role-tagged edition pairs.
    edition_pairs = [
        (
            {"title": "Les Misérables", "author": "Victor Hugo"},
            {"title": "Les Miserables", "author": "Victor Hugo"},
        ),
        (
            {"title": "Solaris", "author": "Stanisław Lem"},
            {"title": "Solaris: A Novel", "author": "Stanislaw Lem"},
        ),
        (
            {"title": "Blindness", "author": "Jose Saramago"},
            {
                "title": "Blindness",
                "author": "José Saramago, Giovanni Pontiero (Translator)",
            },
        ),
        (
            {"title": "The Odyssey", "author": "Homer"},
            {
                "title": "The Odyssey",
                "author": "Homer, Robert Fagles (Translator), Ian McKellen [Narrator]",
            },
        ),
        (
            {"title": "The Blue Fox", "author": "Sjón, Victoria Cribb (Translator)"},
            {"title": "The Blue Fox", "author": "Sjon"},
        ),
        (
            {
                "title": "One Hundred Years of Solitude",
                "author": "Gabriel García Márquez [Author], Edith Grossman [Translator]",
            },
            {
                "title": "One Hundred Years of Solitude",
                "author": "Gabriel Garcia Marquez",
            },
        ),
        (
            {"title": "The Snowman", "author": "Jo Nesbø"},
            {"title": "The Snowman", "author": "Jo Nesbo"},
        ),
        (
            {"title": "My Struggle", "author": "Karl Ove Knausgård"},
            {"title": "My Struggle", "author": "Karl Ove Knausgard"},
        ),
        (
            {"title": "Æon & Œuvre", "author": "Große Straße"},
            {"title": "Aeon & Oeuvre", "author": "Grosse Strasse"},
        ),
        (
            {
                "title": "Crime and Punishment",
                "author": "Fyodor Dostoevsky, Translated by Richard Pevear",
            },
            {"title": "Crime and Punishment", "author": "Fyodor Dostoevsky"},
        ),
        (
            {"title": "The Sagas", "author": "Þórbergur Þórðarson"},
            {"title": "The Sagas", "author": "Thorbergur Thordarson"},
        ),
    ]

    with connect() as con:
        for left, right in edition_pairs:
            # WorkIdentityIndex (both directions)
            assert WorkIdentityIndex.from_items([left]).matches(right), (left, right)
            assert WorkIdentityIndex.from_items([right]).matches(left), (left, right)

            # AsymmetricIdentityLookup (both directions)
            left_lookup = AsymmetricIdentityLookup.from_rows([left])
            right_lookup = AsymmetricIdentityLookup.from_rows([right])
            assert left_lookup.matches(right), (left, right)
            assert right_lookup.matches(left), (left, right)
            assert left_lookup.matching_rows(right) == [left], (left, right)

            # Pairwise asymmetric row matcher (both directions)
            assert book_rows_match_asymmetrically(left, right), (left, right)
            assert book_rows_match_asymmetrically(right, left), (left, right)

            # book_identity_match_keys intersection
            left_keys = book_identity_match_keys(left["title"], left["author"])
            right_keys = book_identity_match_keys(right["title"], right["author"])
            assert left_keys & right_keys, (left, right)

            # Python and SQLite book_identity_matches (both directions)
            assert book_identity_matches(
                left["title"], left["author"], right["title"], right["author"]
            ), (left, right)
            assert book_identity_matches(
                right["title"], right["author"], left["title"], left["author"]
            ), (left, right)
            sql_match = con.execute(
                "SELECT book_identity_matches(?, ?, ?, ?)",
                (left["title"], left["author"], right["title"], right["author"]),
            ).fetchone()[0]
            assert bool(sql_match), (left, right)

            # ReadIdentityIndex (both direct and precomputed candidate_keys)
            read_idx = ReadIdentityIndex.from_reads([left])
            assert read_idx.matches(right), (left, right)
            assert read_idx.matches(
                right, candidate_keys=book_row_exact_and_prefix_match_keys(right)
            ), (left, right)

        # Fallback when a row contains ONLY excluded contributor roles.
        fallback_rows = [
            {"title": "Anonymous Classic", "author": "Emily Wilson (Translator)"},
            {"title": "Anonymous Classic", "author": "Emily Wilson [Translator]"},
            {"title": "Anonymous Classic", "author": "Translated by Emily Wilson"},
            {"title": "Anonymous Classic", "author": "Emily Wilson - Translator"},
        ]
        base_fallback = fallback_rows[0]
        for other in fallback_rows[1:]:
            assert WorkIdentityIndex.from_items([base_fallback]).matches(other)
            assert AsymmetricIdentityLookup.from_rows([base_fallback]).matches(other)
            assert book_rows_match_asymmetrically(base_fallback, other)
            assert book_identity_matches(
                base_fallback["title"],
                base_fallback["author"],
                other["title"],
                other["author"],
            )

        # Distinct works sharing only a non-author role contributor must NEVER collide.
        excluded_roles = (
            "Translator",
            "Narrator",
            "Editor",
            "Illustrator",
            "Introduction",
            "Foreword",
            "Afterword",
        )
        for role in excluded_roles:
            row_a = {
                "title": f"Shared Anthology {role}",
                "author": f"Author Alpha, Shared Contributor ({role})",
            }
            row_b = {
                "title": f"Shared Anthology {role}",
                "author": f"Author Beta, Shared Contributor [{role}]",
            }
            assert not WorkIdentityIndex.from_items([row_a]).matches(row_b), role
            assert not AsymmetricIdentityLookup.from_rows([row_a]).matches(row_b), role
            assert not book_rows_match_asymmetrically(row_a, row_b), role
            assert not book_identity_matches(
                row_a["title"], row_a["author"], row_b["title"], row_b["author"]
            ), role
            assert not bool(
                con.execute(
                    "SELECT book_identity_matches(?, ?, ?, ?)",
                    (row_a["title"], row_a["author"], row_b["title"], row_b["author"]),
                ).fetchone()[0]
            ), role

        # Distinct subtitled series volumes continue to reject prefix-to-prefix matches.
        sequel_pairs = [
            (
                {
                    "title": "The Dark Tower: The Gunslinger",
                    "author": "Stephen King",
                },
                {
                    "title": "The Dark Tower: The Drawing of the Three",
                    "author": "Stephen King",
                },
            ),
            (
                {
                    "title": "Les Misérables: The First Chronicle",
                    "author": "Victor Hugo",
                },
                {
                    "title": "Les Miserables: The Second Chronicle",
                    "author": "Victor Hugo",
                },
            ),
        ]
        for left_seq, right_seq in sequel_pairs:
            assert not WorkIdentityIndex.from_items([left_seq]).matches(right_seq)
            assert not AsymmetricIdentityLookup.from_rows([left_seq]).matches(right_seq)
            assert not book_rows_match_asymmetrically(left_seq, right_seq)
            assert not book_identity_matches(
                left_seq["title"],
                left_seq["author"],
                right_seq["title"],
                right_seq["author"],
            )

        # Non-Latin scripts remain intact across all matchers.
        for non_latin in (
            {"title": "Война и мир", "author": "Лев Толстой"},
            {"title": "バトル・ロワイアル", "author": "高見広春"},
        ):
            assert WorkIdentityIndex.from_items([non_latin]).matches(non_latin)
            assert AsymmetricIdentityLookup.from_rows([non_latin]).matches(non_latin)
            assert book_identity_matches(
                non_latin["title"],
                non_latin["author"],
                non_latin["title"],
                non_latin["author"],
            )

    # Guardrails: book_identity and normalize_key remain untouched.
    assert book_identity("Les Misérables", "Stanisław Lem") == "les misérables\x1fstanisław lem"
    assert normalize_key("Les Misérables", "Stanisław Lem") == "les mis rables stanis aw lem"

    # Pure-ASCII fast path reuses the bounded ASCII caches without invoking folded caches.
    identity_mod._cached_book_author_identity_keys.cache_clear()
    identity_mod._cached_split_title_match_keys.cache_clear()
    identity_mod._cached_folded_author_identity_keys.cache_clear()
    identity_mod._cached_folded_split_title_match_keys.cache_clear()

    ascii_row = {"title": "Piranesi", "author": "Susanna Clarke"}
    _ = book_row_exact_and_prefix_match_keys(ascii_row)
    _ = book_row_exact_and_prefix_match_keys(ascii_row)
    assert identity_mod._cached_book_author_identity_keys.cache_info().hits >= 1
    assert identity_mod._cached_split_title_match_keys.cache_info().hits >= 1
    assert identity_mod._cached_folded_author_identity_keys.cache_info().currsize == 0
    assert identity_mod._cached_folded_split_title_match_keys.cache_info().currsize == 0


def test_unified_folded_identity_suppresses_editions_in_discover_digest_decisions_and_shelves(
    database,
):
    from afterword_engine import main as main_mod
    from afterword_engine.database import connect
    from afterword_engine.digest import _candidate_rows
    from afterword_engine.identity import AsymmetricIdentityLookup, WorkIdentityIndex
    from afterword_engine.quality import (
        _DECISION_IDENTITY_CACHE,
        active_decision_identity_index,
    )

    with transaction() as con:
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM reads")
        con.execute("DELETE FROM feedback")
        con.execute("DELETE FROM goodreads_shelf_items")

    # 1) Shortlisted accented edition should suppress plain-ASCII edition in Discover & Digest.
    shortlisted_id = add_candidate("Les Misérables", "Victor Hugo", status="saved", score=95.0)
    shortlisted_dupe_id = add_candidate(
        "Les Miserables", "Victor Hugo", status="recommended", score=94.0
    )

    # 2) Dismissed (rejected) accented + role-tagged edition should suppress plain-ASCII edition.
    dismissed_id = add_candidate(
        "One Hundred Years of Solitude",
        "Gabriel García Márquez [Author], Edith Grossman [Translator]",
        status="rejected",
        score=93.0,
    )
    dismissed_dupe_id = add_candidate(
        "One Hundred Years of Solitude",
        "Gabriel Garcia Marquez",
        status="recommended",
        score=92.0,
    )

    # 3) Deferred (maybe_later) accented edition should suppress plain-ASCII subtitled edition.
    deferred_id = add_candidate("Solaris", "Stanisław Lem", status="maybe_later", score=91.0)
    deferred_dupe_id = add_candidate(
        "Solaris: A Novel", "Stanislaw Lem", status="recommended", score=90.0
    )

    # 4) Duplicate recommended editions differing by accent & translator role should dedupe to one.
    dedupe_primary_id = add_candidate(
        "Blindness",
        "José Saramago, Giovanni Pontiero (Translator)",
        status="recommended",
        score=89.0,
    )
    dedupe_secondary_id = add_candidate(
        "Blindness", "Jose Saramago", status="recommended", score=88.0
    )

    # 5) Unrelated work sharing only a translator must remain visible.
    unrelated_id = add_candidate(
        "The Story of the Stone",
        "Cao Xueqin, Edith Grossman [Translator]",
        status="recommended",
        score=87.0,
    )

    all_cids = (
        shortlisted_id,
        shortlisted_dupe_id,
        dismissed_id,
        dismissed_dupe_id,
        deferred_id,
        deferred_dupe_id,
        dedupe_primary_id,
        dedupe_secondary_id,
        unrelated_id,
    )
    with transaction() as con:
        for cid in all_cids:
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted', quality_score=0.92 "
                "WHERE candidate_id=?",
                (cid,),
            )
        con.execute(
            "INSERT INTO feedback(candidate_id, action) VALUES(?, 'reject')",
            (dismissed_id,),
        )
        con.executemany(
            "INSERT INTO goodreads_shelf_items(shelf, source, title, author, additional_authors) "
            "VALUES(?, 'goodreads_csv', ?, ?, ?)",
            [
                (
                    "currently-reading",
                    "The Snowman",
                    "Jo Nesbø [Author]",
                    "Don Bartlett [Translator]",
                ),
                (
                    "did-not-finish",
                    "Crime and Punishment",
                    "Fyodor Dostoevsky, Translated by Richard Pevear",
                    "",
                ),
            ],
        )

    main_mod._READ_IDENTITY_CACHE.clear()
    _DECISION_IDENTITY_CACHE.clear()

    # Decision suppression check (quality.active_decision_identity_index)
    decision_idx = active_decision_identity_index()
    assert decision_idx.matches(
        {"title": "One Hundred Years of Solitude", "author": "Gabriel Garcia Marquez"}
    )
    assert decision_idx.matches({"title": "Solaris: A Novel", "author": "Stanislaw Lem"})
    assert not decision_idx.matches(
        {
            "title": "The Story of the Stone",
            "author": "Cao Xueqin, Edith Grossman [Translator]",
        }
    )

    # Discover check (main.recommendation_list)
    discover_ids = {item["id"] for item in recommendation_list(status="recommended", limit=50)}
    assert shortlisted_dupe_id not in discover_ids
    assert dismissed_dupe_id not in discover_ids
    assert deferred_dupe_id not in discover_ids
    assert len(discover_ids & {dedupe_primary_id, dedupe_secondary_id}) == 1
    assert unrelated_id in discover_ids

    # Weekly Digest check (digest._candidate_rows)
    digest_ids = {
        item["id"]
        for item in _candidate_rows(
            {"minimum_score": 80.0, "only_new": False, "maximum_books": 20},
            include_seen=True,
        )
    }
    assert shortlisted_dupe_id not in digest_ids
    assert dismissed_dupe_id not in digest_ids
    assert deferred_dupe_id not in digest_ids
    assert len(digest_ids & {dedupe_primary_id, dedupe_secondary_id}) == 1
    assert unrelated_id in digest_ids

    # Active-shelf filtering check (database.py WorkIdentityIndex & scoring.py AsymmetricIdentityLookup)
    with connect() as con:
        shelf_rows = [
            dict(row)
            for row in con.execute(
                "SELECT shelf, source, title, author, additional_authors, isbn, openlibrary_work_id "
                "FROM goodreads_shelf_items WHERE shelf IN ('currently-reading', 'did-not-finish')"
            ).fetchall()
        ]
    shelf_work_index = WorkIdentityIndex.from_items(shelf_rows)
    shelf_asym_lookup = AsymmetricIdentityLookup.from_rows(shelf_rows)

    for candidate in (
        {"title": "The Snowman", "author": "Jo Nesbo"},
        {"title": "Crime and Punishment", "author": "Fyodor Dostoevsky"},
    ):
        assert shelf_work_index.matches(candidate)
        assert shelf_asym_lookup.matches(candidate)

    # Unrelated book sharing only the translator on an active shelf must not match.
    unrelated_translator_book = {
        "title": "The Snowman",
        "author": "Another Author, Don Bartlett (Translator)",
    }
    assert not shelf_work_index.matches(unrelated_translator_book)
    assert not shelf_asym_lookup.matches(unrelated_translator_book)


def test_decoupled_folded_author_dispatch_and_particle_surname_and_secondary_role_parity(
    monkeypatch,
):
    from afterword_engine import identity as identity_mod
    from afterword_engine.identity import (
        AsymmetricIdentityLookup,
        WorkIdentityIndex,
        book_row_slate_author_keys_readonly,
        book_rows_match_asymmetrically,
    )

    # 0) Non-ASCII title punctuation/diacritics must not force pure-ASCII authors
    #    onto _folded_author_identity_state.
    folded_author_calls: list[tuple[object, object]] = []
    orig_folded_author_state = identity_mod._folded_author_identity_state

    def _spy_folded_author_state(author: object, additional_authors: object = ""):
        folded_author_calls.append((author, additional_authors))
        return orig_folded_author_state(author, additional_authors)

    monkeypatch.setattr(
        identity_mod, "_folded_author_identity_state", _spy_folded_author_state
    )
    exact_titles, _, author_keys, unknown_key = (
        identity_mod._resolved_title_and_author_identity_state(
            "Les Misérables — Édition",
            "Victor Hugo",
            "Jane Doe (Reader)",
        )
    )
    assert "les miserables edition" in exact_titles
    assert author_keys == {"victor hugo"}
    assert unknown_key is None
    assert folded_author_calls == []
    monkeypatch.undo()

    # 1) Pure-ASCII inverted particle surnames and accented inverted particle surnames
    #    must stay combined (single- and compound-particle) in slate keys and all matchers.
    particle_cases = [
        ("de Beauvoir, Simone", "simone de beauvoir", "Other, Simone"),
        ("de Beauvoir, Simône", "simone de beauvoir", "Other, Simone"),
        ("Le Guin, Ursula K.", "ursula k le guin", "Other, Ursula K."),
        ("Le Guín, Úrsula K.", "ursula k le guin", "Other, Ursula K."),
        ("de la Mare, Walter", "walter de la mare", "Other, Walter"),
        ("de la Mare, Wálter", "walter de la mare", "Other, Walter"),
        ("van der Post, Laurens", "laurens van der post", "Other, Laurens"),
        ("van den Berg, Láura", "laura van den berg", "Other, Laura"),
        ("von der Leyen, Úrsula", "ursula von der leyen", "Other, Ursula"),
    ]
    for raw_author, expected_key, colliding_given_name in particle_cases:
        assert book_row_slate_author_keys_readonly({"author": raw_author}) == {
            expected_key
        }
        assert identity_mod._folded_author_identity_keys_uncached(raw_author) == {
            expected_key
        }

        non_ascii_read = {
            "title": "Mémoires — Édition spéciale",
            "author": raw_author,
        }
        ascii_candidate = {
            "title": "Memoires - Edition speciale",
            "author": raw_author,
        }
        wrong_author_candidate = {
            "title": "Memoires - Edition speciale",
            "author": colliding_given_name,
        }

        work_idx = WorkIdentityIndex.from_items([non_ascii_read])
        read_idx = ReadIdentityIndex.from_reads([non_ascii_read])
        asym_idx = AsymmetricIdentityLookup.from_rows([non_ascii_read])

        assert work_idx.matches(ascii_candidate), raw_author
        assert read_idx.matches(ascii_candidate), raw_author
        assert asym_idx.matches(ascii_candidate), raw_author
        assert book_rows_match_asymmetrically(non_ascii_read, ascii_candidate), raw_author

        assert not work_idx.matches(wrong_author_candidate), raw_author
        assert not read_idx.matches(wrong_author_candidate), raw_author
        assert not asym_idx.matches(wrong_author_candidate), raw_author
        assert not book_rows_match_asymmetrically(
            non_ascii_read, wrong_author_candidate
        ), raw_author

    # Explicit co-author separators still split two-segment particle + single-word credits.
    assert book_row_slate_author_keys_readonly(
        {"author": "de Beauvoir & Simone"}
    ) == {"de beauvoir", "simone"}
    assert identity_mod._folded_author_identity_keys_uncached(
        "de la Mare & Wálter"
    ) == {"de la mare", "walter"}

    # 2) Secondary roles covered by _SECONDARY_ROLE_CLAUSE_RE (beyond _EXCLUDED_ROLE_HINT)
    #    must be filtered in both (...) and [...] forms across ASCII and non-ASCII titles/authors,
    #    including omitted-subtitle prefix matching (which requires clean full author sets).
    secondary_roles = (
        "Reader",
        "Compiler",
        "Cover Artist",
        "Adapter",
        "Performer",
        "Commentary",
        "Notes",
        "Preface",
        "Photographer",
        "Trans.",
    )
    for role in secondary_roles:
        for bracket_open, bracket_close in (("(", ")"), ("[", "]")):
            tagged_secondary = f"Alex Mercer {bracket_open}{role}{bracket_close}"
            # Pure-ASCII primary author with non-ASCII title + subtitled vs bare edition.
            ascii_author_read = {
                "title": "Les Misérables: A Story of Redemption",
                "author": "Victor Hugo",
                "additional_authors": tagged_secondary,
            }
            ascii_author_bare = {
                "title": "Les Miserables",
                "author": "Victor Hugo",
            }
            # Accented primary author (always folded path) with non-ASCII title.
            accented_author_read = {
                "title": "L’Étranger: Collected Edition",
                "author": f"Stanisław Lem, {tagged_secondary}",
            }
            accented_author_bare = {
                "title": "L'Etranger",
                "author": "Stanislaw Lem",
            }
            unrelated_as_primary = {
                "title": "L'Etranger",
                "author": "Alex Mercer",
            }

            assert book_row_slate_author_keys_readonly(ascii_author_read) == {
                "victor hugo"
            }
            assert book_row_slate_author_keys_readonly(accented_author_read) == {
                "stanislaw lem"
            }

            for read_row, bare_row in (
                (ascii_author_read, ascii_author_bare),
                (accented_author_read, accented_author_bare),
            ):
                work_idx = WorkIdentityIndex.from_items([read_row])
                read_idx = ReadIdentityIndex.from_reads([read_row])
                asym_idx = AsymmetricIdentityLookup.from_rows([read_row])

                assert work_idx.matches(bare_row), (role, bracket_open)
                assert read_idx.matches(bare_row), (role, bracket_open)
                assert asym_idx.matches(bare_row), (role, bracket_open)
                assert book_rows_match_asymmetrically(read_row, bare_row), (
                    role,
                    bracket_open,
                )

            accented_work_idx = WorkIdentityIndex.from_items([accented_author_read])
            accented_read_idx = ReadIdentityIndex.from_reads([accented_author_read])
            accented_asym_idx = AsymmetricIdentityLookup.from_rows(
                [accented_author_read]
            )
            assert not accented_work_idx.matches(unrelated_as_primary)
            assert not accented_read_idx.matches(unrelated_as_primary)
            assert not accented_asym_idx.matches(unrelated_as_primary)
            assert not book_rows_match_asymmetrically(
                accented_author_read, unrelated_as_primary
            )

    # 3) Edge cases: secondary-only fallback, explicit author overrides, leading/trailing credits,
    #    and omitted-subtitle sequel guard.
    for secondary_only in (
        "Alex Mercer (Reader)",
        "Alex Mercer [Compiler]",
        "Alex Mercer (Cover Artist)",
        "Alex Mercer (Editor)",
        "Translated by Alex Mercer",
        "Alex Mercer - Translator",
    ):
        assert book_row_slate_author_keys_readonly({"author": secondary_only}) == {
            "alex mercer"
        }
        assert identity_mod._folded_author_identity_keys_uncached(secondary_only) == {
            "alex mercer"
        }

    # Explicit author overrides remain primary contributors with role tags stripped.
    assert book_row_slate_author_keys_readonly(
        {"author": "José Saramago (Author, Illustrator), Alex Mercer (Cover Artist)"}
    ) == {"jose saramago"}
    assert book_row_slate_author_keys_readonly(
        {"author": "Gabriel García Márquez [Author], Sam Lee [Reader]"}
    ) == {"gabriel garcia marquez"}
    assert book_row_slate_author_keys_readonly(
        {"author": "Stanisław Lem, Translated by Bill Johnston"}
    ) == {"stanislaw lem"}

    # Omitted-subtitle sequel guard stays intact for non-ASCII titles with particle surnames.
    sequel_one = {"title": "Chroniques: Book One", "author": "de la Mare, Walter"}
    sequel_two = {"title": "Chroniques: Book Two", "author": "de la Mare, Walter"}
    assert not book_rows_match_asymmetrically(sequel_one, sequel_two)
    assert not WorkIdentityIndex.from_items([sequel_one]).matches(sequel_two)
    assert not ReadIdentityIndex.from_reads([sequel_one]).matches(sequel_two)
    assert not AsymmetricIdentityLookup.from_rows([sequel_one]).matches(sequel_two)
def test_shared_folded_title_and_author_predicates_preserve_guardrails():
    from afterword_engine.identity import (
        book_catalog_title_identity_key,
        canonical_part,
        clean_author_query,
        folded_author_cache_key,
        folded_author_matches,
        folded_title_matches,
    )

    # Folded title matching: diacritics, explicit genre/edition subtitles, and omitted-subtitle prefix.
    assert folded_title_matches("Cien anos de soledad", "Cien años de soledad")
    assert folded_title_matches("Piranesi", "Piranesi: A Novel")
    assert folded_title_matches("Piranesi: A Novel", "Piranesi")
    assert folded_title_matches("Dune", "Dune: Deluxe Edition")
    assert folded_title_matches("The Dark Tower", "The Dark Tower: The Gunslinger")

    # Strict sequel separation: never match distinct sequels or prefix-to-prefix.
    assert not folded_title_matches("Dune", "Dune: Messiah")
    assert not folded_title_matches(
        "The Dark Tower: The Gunslinger",
        "The Dark Tower: The Drawing of the Three",
    )
    assert not folded_title_matches("", "Dune")
    assert not folded_title_matches("Dune", None)

    # Folded author matching: diacritics, role tags, primary priority, and initial+surname fallback.
    assert folded_author_matches("Gabriel Garcia Marquez", "Gabriel García Márquez")
    assert folded_author_matches("Jose Saramago", ["José Saramago"])
    assert folded_author_matches("Frank Herbert (Author)", ["Frank Herbert"])
    assert folded_author_matches("F. Herbert", ["Frank Herbert"])
    assert folded_author_matches("Ursula K. Le Guin", ["Ursula Le Guin"])
    assert not folded_author_matches("Brian Herbert", ["Frank Herbert"])
    assert not folded_author_matches("Herbert", ["Frank Herbert"])
    assert not folded_author_matches(
        "José Saramago (Author), Giovanni Pontiero (Translator)",
        ["Giovanni Pontiero"],
    )

    # Query cleaning and cache-key normalization.
    assert clean_author_query("Frank Herbert (Author)") == "Frank Herbert"
    assert clean_author_query("Frank Herbert [Author]") == "Frank Herbert"
    assert (
        clean_author_query("José Saramago (Author), Giovanni Pontiero (Translator)")
        == "José Saramago"
    )
    assert clean_author_query("Unknown (Author)") == ""
    assert folded_author_cache_key("Gabriel García Márquez (Author)") == folded_author_cache_key(
        "Gabriel Garcia Marquez"
    )

    # Backward compatibility: unfolded helpers stay unfolded.
    assert canonical_part("Cien años de soledad") == "cien años de soledad"
    assert book_catalog_title_identity_key("Cien años de soledad") == "cien años de soledad"


def test_read_identity_index_matching_rows_parity_order_and_guards():
    import pytest

    from afterword_engine.identity import (
        WorkIdentityIndex,
        book_row_exact_and_prefix_match_keys,
        book_row_identity_match_keys,
    )

    # Default retain_rows=False raises ValueError on matching_rows().
    membership_only = ReadIdentityIndex.from_reads(
        [{"id": 1, "title": "Dune", "author": "Frank Herbert"}]
    )
    assert membership_only.matches({"title": "Dune", "author": "Frank Herbert"})
    with pytest.raises(ValueError, match="retain_rows=True"):
        membership_only.matching_rows({"title": "Dune", "author": "Frank Herbert"})

    # Empty retained index returns [] without raising.
    empty_retained = ReadIdentityIndex.from_reads([], retain_rows=True)
    assert empty_retained.matching_rows({"title": "Dune", "author": "Frank Herbert"}) == []

    # Build a retained index from a single-pass generator covering ISBN, work ID,
    # co-author, bare/subtitled prefix, sequels, unknown-author rows, and duplicates.
    row_isbn_first = {
        "id": 10,
        "title": "Dune",
        "author": "Frank Herbert",
        "isbn": "978-0-441-17271-9",
        "rating": 4,
    }
    row_isbn_second = {
        "id": 20,
        "title": "Dune: Deluxe Edition",
        "author": "Frank Herbert",
        "isbn": "9780441172719",
        "rating": 5,
    }
    row_work_id = {
        "id": 30,
        "title": "Completely Different Localized Title",
        "author": "Someone Else",
        "openlibrary_work_id": "/works/OL893415W",
    }
    row_coauthor = {
        "id": 40,
        "title": "Good Omens",
        "author": "Terry Pratchett",
        "additional_authors": "Neil Gaiman",
    }
    row_subtitled_one = {
        "id": 50,
        "title": "The Dark Tower: The Gunslinger",
        "author": "Stephen King",
    }
    row_bare_prefix = {
        "id": 60,
        "title": "Foundation",
        "author": "Isaac Asimov",
    }
    row_unknown_author = {
        "id": 70,
        "title": "Mystery Monograph",
        "author": "Unknown author",
    }
    row_known_for_unknown_query = {
        "id": 80,
        "title": "Shared Title Story",
        "author": "Author Alpha",
        "isbn": "9780143127741",
    }
    row_unrelated_same_title = {
        "id": 90,
        "title": "Shared Title Story",
        "author": "Author Beta",
    }

    indexed_rows = [
        row_isbn_first,
        row_isbn_second,
        row_work_id,
        row_coauthor,
        row_subtitled_one,
        row_bare_prefix,
        row_unknown_author,
        row_known_for_unknown_query,
        row_unrelated_same_title,
    ]
    index = ReadIdentityIndex.from_reads(iter(indexed_rows), retain_rows=True)
    # Retained index remains hashable and equal to non-retained index with same keys.
    assert hash(index) == hash(ReadIdentityIndex.from_reads(indexed_rows))

    # Multi-key hit (ISBN + title/author) deduplicates and preserves original insertion order.
    dune_query = {
        "title": "Dune",
        "author": "Frank Herbert",
        "isbn": "9780441172719",
    }
    assert index.matching_rows(dune_query) == [row_isbn_first, row_isbn_second]
    assert index.matching_rows(
        dune_query,
        candidate_keys=book_row_identity_match_keys(dune_query),
    ) == [row_isbn_first, row_isbn_second]
    assert index.matching_rows(
        dune_query,
        candidate_keys=book_row_exact_and_prefix_match_keys(dune_query),
    ) == [row_isbn_first, row_isbn_second]

    # Open Library work ID match.
    work_query = {
        "title": "Other Edition",
        "author": "Different Credit",
        "openlibrary_work_id": "/works/OL893415W",
    }
    assert index.matching_rows(work_query) == [row_work_id]

    # Co-author match via additional_authors.
    assert index.matching_rows(
        {"title": "Good Omens", "author": "Neil Gaiman"}
    ) == [row_coauthor]

    # Asymmetric bare-to-subtitled prefix matching in both directions.
    assert index.matching_rows(
        {"title": "The Dark Tower", "author": "Stephen King"}
    ) == [row_subtitled_one]
    assert index.matching_rows(
        {"title": "Foundation: Special Edition", "author": "Isaac Asimov"}
    ) == [row_bare_prefix]

    # Distinct subtitle sequel rejection (prefix-to-prefix must not match).
    sequel_query = {
        "title": "The Dark Tower: The Drawing of the Three",
        "author": "Stephen King",
    }
    assert not index.matches(sequel_query)
    assert index.matching_rows(sequel_query) == []

    # Unknown-author title fallback:
    # 1) Known-author query against unknown-author indexed row is disabled by default
    #    and requires explicit opt-in via allow_unknown_author_read_title_wildcards=True.
    known_query = {"title": "Mystery Monograph", "author": "Jane Doe"}
    assert not index.matches(known_query)
    assert index.matching_rows(known_query) == []
    assert index.matching_rows(
        known_query,
        candidate_keys=WorkIdentityIndex.from_items([known_query]),
    ) == []

    wildcard_index = ReadIdentityIndex.from_reads(
        iter(indexed_rows),
        retain_rows=True,
        allow_unknown_author_read_title_wildcards=True,
    )
    assert wildcard_index.matches(known_query)
    assert wildcard_index.matching_rows(known_query) == [row_unknown_author]
    assert wildcard_index.matching_rows(
        known_query,
        candidate_keys=WorkIdentityIndex.from_items([known_query]),
    ) == [row_unknown_author]

    # 2) Unknown-author query (without ISBN/work ID) against known-author indexed rows.
    unknown_title_only_query = {
        "title": "Shared Title Story",
        "author": "Unknown author",
    }
    assert index.matches(unknown_title_only_query)
    assert index.matching_rows(unknown_title_only_query) == [
        row_known_for_unknown_query,
        row_unrelated_same_title,
    ]
    assert index.matching_rows(
        unknown_title_only_query,
        candidate_keys=book_row_exact_and_prefix_match_keys(unknown_title_only_query),
    ) == [row_known_for_unknown_query, row_unrelated_same_title]

    # Primary match precedence: an unknown-author query with an ISBN hit must NOT
    # fall back to title-only matching and pull in unrelated rows sharing the title.
    unknown_with_isbn_query = {
        "title": "Shared Title Story",
        "author": "Unknown author",
        "isbn": "9780143127741",
    }
    assert index.matching_rows(unknown_with_isbn_query) == [row_known_for_unknown_query]
    assert index.matching_rows(
        unknown_with_isbn_query,
        candidate_keys=book_row_identity_match_keys(unknown_with_isbn_query),
    ) == [row_known_for_unknown_query]


def test_inverted_middle_name_and_multi_initial_authors_and_secondary_role_guard():
    from afterword_engine.identity import (
        _folded_author_identity_keys_uncached,
        book_author_display_map,
        book_author_identity_keys,
        book_row_slate_author_keys_readonly,
    )

    cases = [
        ("George R. R. Martin", "Martin, George R. R.", "george r r martin", "A Game of Thrones"),
        ("Edgar Allan Poe", "Poe, Edgar Allan", "edgar allan poe", "The Tell-Tale Heart"),
        ("Arthur Conan Doyle", "Doyle, Arthur Conan", "arthur conan doyle", "The Hound of the Baskervilles"),
        ("David Foster Wallace", "Wallace, David Foster", "david foster wallace", "Infinite Jest"),
        ("Harriet Beecher Stowe", "Stowe, Harriet Beecher", "harriet beecher stowe", "Uncle Tom's Cabin"),
        ("Ursula Kroeber Le Guin", "Le Guin, Ursula Kroeber", "ursula kroeber le guin", "A Wizard of Earthsea"),
        ("Ursula Kroeber L. Le Guin", "Le Guin, Ursula Kroeber L.", "ursula kroeber l le guin", "The Tombs of Atuan"),
    ]

    for direct, inverted, expected_key, title in cases:
        assert book_author_identity_keys(direct) == {expected_key}
        assert book_author_identity_keys(inverted) == {expected_key}
        assert _folded_author_identity_keys_uncached(direct) == {expected_key}
        assert _folded_author_identity_keys_uncached(inverted) == {expected_key}
        assert book_row_slate_author_keys_readonly({"author": direct}) == {expected_key}
        assert book_row_slate_author_keys_readonly({"author": inverted}) == {expected_key}
        assert book_author_display_map(inverted) == {expected_key: inverted}

        # Bidirectional ReadIdentityIndex matching between direct and inverted forms.
        direct_index = ReadIdentityIndex.from_reads([{"title": title, "author": direct}])
        assert direct_index.matches({"title": title, "author": inverted}) is True
        inverted_index = ReadIdentityIndex.from_reads([{"title": title, "author": inverted}])
        assert inverted_index.matches({"title": title, "author": direct}) is True

    # Unrelated authors sharing a surname must not collide on bare surname keys.
    assert book_author_identity_keys("Martin, George R. R.").isdisjoint(
        book_author_identity_keys("Martin, Mary Jane")
    )
    assert _folded_author_identity_keys_uncached("Martin, George R. R.").isdisjoint(
        _folded_author_identity_keys_uncached("Martin, Mary Jane")
    )

    # Secondary-role guard: mononym + two-word secondary contributor stays split,
    # while inverted single-token or trailing-initial secondary contributor still inverts.
    assert book_author_identity_keys("Homer, Emily Wilson (Translator)") == {"homer"}
    assert _folded_author_identity_keys_uncached("Homer, Emily Wilson (Translator)") == {"homer"}
    assert book_author_identity_keys("Plato, Desmond Lee (Translator)") == {"plato"}
    assert book_author_identity_keys("Wilson, Emily (Translator)") == {"emily wilson"}
    assert book_author_identity_keys("Martin, George R. R. (Editor)") == {"george r r martin"}

    # Comma-separated co-authors with two-word non-particle first segments stay split.
    assert book_author_identity_keys("Neil Gaiman, Terry Pratchett") == {
        "neil gaiman",
        "terry pratchett",
    }

def test_derive_series_metadata_and_canonical_series_key():
    from afterword_engine.identity import canonical_series_key, derive_series_metadata

    numbered = derive_series_metadata("Dune Messiah (Dune, #2)", ["Science Fiction"])
    assert numbered.series_label == "Dune #2"
    assert numbered.series_name == "Dune"
    assert numbered.series_volume == "2"
    assert numbered.is_standalone is False
    assert canonical_series_key(numbered.series_name) == "dune"

    the_series = derive_series_metadata(
        "Artificial Condition (The Murderbot Diaries, #2)",
        ["Science Fiction"],
    )
    assert the_series.series_label == "The Murderbot Diaries #2"
    assert the_series.series_name == "The Murderbot Diaries"
    assert the_series.series_volume == "2"
    assert the_series.is_standalone is False
    assert canonical_series_key(the_series.series_name) == "the murderbot diaries"
    assert canonical_series_key(series_label="The Murderbot Diaries #2") == "the murderbot diaries"

    tag_only = derive_series_metadata("Hell Bent", ["Fantasy", "series:alex_stern"])
    assert tag_only.series_label == "Alex Stern"
    assert tag_only.series_name == "Alex Stern"
    assert tag_only.series_volume is None
    assert tag_only.is_standalone is False

    standalone = derive_series_metadata("Piranesi", ["Fantasy", "Literary Fiction"])
    assert standalone.series_label is None
    assert standalone.series_name is None
    assert standalone.series_volume is None
    assert standalone.is_standalone is True


def test_started_series_index_matching_and_conservative_single_word_guard():
    from afterword_engine.identity import StartedSeriesIndex

    index = StartedSeriesIndex.from_reads(
        [
            {"title": "All Systems Red (The Murderbot Diaries, #1)", "author": "Martha Wells"},
            {"title": "Rogue Protocol (The Murderbot Diaries, #3)", "author": "Martha Wells"},
            {"title": "Dune", "author": "Frank Herbert"},
            {"title": "Foundation (Foundation, #1)", "author": "Isaac Asimov"},
        ]
    )

    # Multi-word series matches and reports highest read volume (#3).
    is_cont, context = index.match_candidate(
        {"title": "Exit Strategy (The Murderbot Diaries, #4)", "author": "Martha Wells"},
        series_name="The Murderbot Diaries",
        series_label="The Murderbot Diaries #4",
    )
    assert is_cont is True
    assert context == "Continues The Murderbot Diaries (read #3)"

    # Eponymous Book 1 fallback: bare read "Dune" by Frank Herbert matches "Dune Messiah (Dune, #2)".
    dune_cont, dune_context = index.match_candidate(
        {"title": "Dune Messiah (Dune, #2)", "author": "Frank Herbert"},
        series_name="Dune",
        series_label="Dune #2",
    )
    assert dune_cont is True
    assert dune_context == "Continues Dune"

    # Eponymous Book 1 fallback requires author overlap.
    assert index.match_candidate(
        {"title": "Sandstorms (Dune, #2)", "author": "Unrelated Writer"},
        series_name="Dune",
        series_label="Dune #2",
    ) == (False, None)

    # Explicit single-word series also requires author overlap to avoid false positives.
    assert index.match_candidate(
        {"title": "Foundation and Empire (Foundation, #2)", "author": "Isaac Asimov"},
        series_name="Foundation",
        series_label="Foundation #2",
    ) == (True, "Continues Foundation (read #1)")

    assert index.match_candidate(
        {"title": "City of Stone (Foundation, #2)", "author": "Different Author"},
        series_name="Foundation",
        series_label="Foundation #2",
    ) == (False, None)

    # Standalone candidate never matches started series.
    assert index.match_candidate(
        {"title": "Piranesi", "author": "Susanna Clarke"},
        series_name=None,
        series_label=None,
    ) == (False, None)


def test_derive_series_metadata_from_label_roundtrips_all_formats():
    from afterword_engine.identity import derive_series_metadata_from_label

    named_vol = derive_series_metadata_from_label("The Expanse #2")
    assert named_vol.series_label == "The Expanse #2"
    assert named_vol.series_name == "The Expanse"
    assert named_vol.series_volume == "2"
    assert named_vol.is_standalone is False

    vol_only = derive_series_metadata_from_label("Vol. 2")
    assert vol_only.series_label == "Vol. 2"
    assert vol_only.series_name is None
    assert vol_only.series_volume == "2"
    assert vol_only.is_standalone is False

    book_only = derive_series_metadata_from_label("Book 3")
    assert book_only.series_label == "Book 3"
    assert book_only.series_name is None
    assert book_only.series_volume == "3"
    assert book_only.is_standalone is False

    named_only = derive_series_metadata_from_label("Alex Stern")
    assert named_only.series_label == "Alex Stern"
    assert named_only.series_name == "Alex Stern"
    assert named_only.series_volume is None
    assert named_only.is_standalone is False

    standalone = derive_series_metadata_from_label(None)
    assert standalone.series_label is None
    assert standalone.series_name is None
    assert standalone.series_volume is None
    assert standalone.is_standalone is True


def test_started_series_index_filters_excluded_reads_by_default():
    from afterword_engine.identity import StartedSeriesIndex

    reads = [
        {
            "title": "All Systems Red (The Murderbot Diaries, #1)",
            "author": "Martha Wells",
            "exclude_from_recommendations": 0,
        },
        {
            "title": "Artificial Condition (The Murderbot Diaries, #2)",
            "author": "Martha Wells",
            "exclude_from_recommendations": 1,
        },
        {
            "title": "Gideon the Ninth (The Locked Tomb, #1)",
            "author": "Tamsyn Muir",
            "exclude_from_recommendations": True,
        },
        {
            "title": "Dune",
            "author": "Frank Herbert",
            "exclude_from_recommendations": 1,
        },
    ]

    default_index = StartedSeriesIndex.from_reads(reads)
    assert set(default_index.entries.keys()) == {"the murderbot diaries"}
    murderbot = default_index.entries["the murderbot diaries"]
    assert murderbot.volumes == ("1",)
    assert murderbot.latest_volume == "1"
    assert "dune" not in default_index.eponymous_titles

    # Excluded-only explicit series does not match sequels by default.
    assert default_index.match_candidate(
        {"title": "Harrow the Ninth (The Locked Tomb, #2)", "author": "Tamsyn Muir"},
        series_name="The Locked Tomb",
        series_label="The Locked Tomb #2",
    ) == (False, None)

    # Excluded eponymous Book 1 read does not match sequels by default.
    assert default_index.match_candidate(
        {"title": "Dune Messiah (Dune, #2)", "author": "Frank Herbert"},
        series_name="Dune",
        series_label="Dune #2",
    ) == (False, None)

    # Mixed series uses only the included volume (#1), not the excluded volume (#2).
    assert default_index.match_candidate(
        {"title": "Rogue Protocol (The Murderbot Diaries, #3)", "author": "Martha Wells"},
        series_name="The Murderbot Diaries",
        series_label="The Murderbot Diaries #3",
    ) == (True, "Continues The Murderbot Diaries (read #1)")

    # Explicit opt-in indexes all excluded reads as well.
    included_index = StartedSeriesIndex.from_reads(reads, include_excluded=True)
    assert set(included_index.entries.keys()) == {"the murderbot diaries", "the locked tomb"}
    assert included_index.entries["the murderbot diaries"].volumes == ("1", "2")
    assert included_index.entries["the murderbot diaries"].latest_volume == "2"
    assert "dune" in included_index.eponymous_titles
    assert included_index.match_candidate(
        {"title": "Harrow the Ninth (The Locked Tomb, #2)", "author": "Tamsyn Muir"},
        series_name="The Locked Tomb",
        series_label="The Locked Tomb #2",
    ) == (True, "Continues The Locked Tomb (read #1)")
    assert included_index.match_candidate(
        {"title": "Dune Messiah (Dune, #2)", "author": "Frank Herbert"},
        series_name="Dune",
        series_label="Dune #2",
    ) == (True, "Continues Dune")


def test_series_volume_classification_and_range_expansion():
    from afterword_engine.identity import (
        MAX_SERIES_GAP_VOLUME,
        canonical_series_key,
        classify_series_volume,
        derive_series_metadata,
        derive_series_metadata_from_label,
        expand_series_volume_core_numbers,
        extract_series_info,
    )

    core = extract_series_info("The Final Empire (Mistborn, #1)")
    assert core.volume == "1"
    assert core.volume_role == "core"
    assert classify_series_volume("1") == "core"
    assert expand_series_volume_core_numbers("1") == (1,)

    prequel = extract_series_info("The Eleventh Metal (Mistborn, #0.5)")
    assert prequel.volume == "0.5"
    assert prequel.volume_role == "novella"
    assert classify_series_volume("0.5") == "novella"
    assert expand_series_volume_core_numbers("0.5") == ()

    mid_novella = extract_series_info("Secret History (Mistborn, #1.5)")
    assert mid_novella.volume == "1.5"
    assert mid_novella.volume_role == "novella"
    assert classify_series_volume("1.5") == "novella"
    assert expand_series_volume_core_numbers("1.5") == ()

    zero_vol = extract_series_info("Prologue (Mistborn, #0)")
    assert zero_vol.volume == "0"
    assert zero_vol.volume_role == "novella"
    assert expand_series_volume_core_numbers("0") == ()

    omnibus = extract_series_info("Mistborn Trilogy (Mistborn, #1-3)", ranges=True)
    assert omnibus.volume == "1-3"
    assert omnibus.volume_role == "omnibus"
    assert classify_series_volume("1-3") == "omnibus"
    assert expand_series_volume_core_numbers("1-3") == (1, 2, 3)

    omnibus_books = extract_series_info("Mistborn Trilogy (Mistborn, Books 1–3)", ranges=True)
    assert omnibus_books.volume == "1-3"
    assert omnibus_books.volume_role == "omnibus"

    meta = derive_series_metadata("Mistborn Trilogy (Mistborn, #1-3)")
    assert meta.series_label == "Mistborn #1-3"
    assert meta.series_name == "Mistborn"
    assert meta.series_volume == "1-3"
    assert meta.series_role == "omnibus"
    assert canonical_series_key(series_label=meta.series_label) == "mistborn"

    roundtrip = derive_series_metadata_from_label("Mistborn #1-3")
    assert roundtrip.series_name == "Mistborn"
    assert roundtrip.series_volume == "1-3"
    assert roundtrip.series_role == "omnibus"

    # Inverted ranges are ignored rather than misclassified as omnibuses
    inverted = extract_series_info("Strange Edition (Mistborn, #3-1)", ranges=True)
    assert inverted.volume is None
    assert inverted.volume_role is None

    # Gap expansion caps safely at MAX_SERIES_GAP_VOLUME so years do not explode
    assert expand_series_volume_core_numbers("2024") == ()
    assert expand_series_volume_core_numbers("1990-1995") == ()
    capped = expand_series_volume_core_numbers(f"1-{MAX_SERIES_GAP_VOLUME + 50}")
    assert capped == tuple(range(1, MAX_SERIES_GAP_VOLUME + 1))


def test_started_series_index_missing_volumes():
    from afterword_engine.identity import StartedSeriesIndex

    index = StartedSeriesIndex.from_reads(
        [
            # Gap at #3
            {"title": "Book One (Gap Saga, #1)", "author": "Author A"},
            {"title": "Book Two (Gap Saga, #2)", "author": "Author A"},
            {"title": "Book Four (Gap Saga, #4)", "author": "Author A"},
            # Omnibus 1-3 + core 4 + novella 0.5 => no gaps
            {"title": "Prequel (Omni Saga, #0.5)", "author": "Author B"},
            {"title": "Trilogy Box (Omni Saga, #1-3)", "author": "Author B"},
            {"title": "Book Four (Omni Saga, #4)", "author": "Author B"},
            # Malformed year volume does not generate huge gap arrays
            {"title": "Book One (Year Saga, #1)", "author": "Author C"},
            {"title": "Special (Year Saga, #2024)", "author": "Author C"},
        ]
    )

    assert index.entries["gap saga"].missing_volumes == ("3",)
    assert index.missing_volumes("gap saga") == ("3",)
    assert index.entries["omni saga"].missing_volumes == ()
    assert index.missing_volumes("omni saga") == ()
    assert index.entries["year saga"].missing_volumes == ()


def test_book_identity_preserves_omnibus_volume_ranges():
    from afterword_engine.identity import book_identity

    assert (
        book_identity("Harry Potter Boxset (Harry Potter, #1-7)", "J.K. Rowling")
        == "harry potter boxset harry potter 1 7\x1fjk rowling"
    )
    assert (
        book_identity("Harry Potter Boxset (Harry Potter, #1-7)", "J.K. Rowling")
        != book_identity("Harry Potter Boxset (Harry Potter, #1-3)", "J.K. Rowling")
    )
    assert (
        book_identity(
            "The Lord of the Rings (The Lord of the Rings, #1-3)", "J.R.R. Tolkien"
        )
        == "the lord of the rings the lord of the rings 1 3\x1fjrr tolkien"
    )





@pytest.mark.parametrize(
    "title",
    [
        "Best Books 2020",
        "The Top Books 100",
        "A Life in Books 1950-1960",
        "Dune, Book 3 - 1984",
        "History Vol. 1914-1918",
    ],
)
def test_years_and_plural_titles_are_not_series_volumes(title: str) -> None:
    from afterword_engine.identity import derive_series_metadata

    assert derive_series_metadata(title).series_volume is None


def test_volume_ranges_do_not_change_book_identity():
    from afterword_engine.identity import derive_series_metadata, extract_series_info

    omnibus = "Magician (The Riftwar Saga, #1-2)"

    assert derive_series_metadata(omnibus).series_volume == "1-2"
    assert book_identity(omnibus, "Raymond E. Feist") != book_identity("Magician", "Raymond E. Feist")
    assert extract_series_info(omnibus).volume is None


def test_promotional_and_long_descriptive_subtitles_match_without_sequel_collisions():
    from afterword_engine.identity import WorkIdentityIndex, book_rows_match_asymmetrically

    # Promotional / book-club / bestseller / award subtitles normalize as explicit edition variants
    promo_pairs = [
        (
            {"title": "Yesteryear", "author": "Caro Claire Burke"},
            {"title": "Yesteryear: A GMA Book Club Pick", "author": "Caro Claire Burke"},
        ),
        (
            {"title": "Yesteryear", "author": "Caro Claire Burke"},
            {"title": "Yesteryear: A GMA Book Club Pick: A Novel (Unabridged)", "author": "Caro Claire Burke"},
        ),
        (
            {"title": "Yesteryear", "author": "Caro Claire Burke"},
            {"title": "Yesteryear (A GMA Book Club Pick)", "author": "Caro Claire Burke"},
        ),
        (
            {"title": "Yesteryear: A Novel", "author": "Caro Claire Burke"},
            {"title": "Yesteryear: A GMA Book Club Pick", "author": "Caro Claire Burke"},
        ),
        (
            {"title": "Tomorrow", "author": "Gabrielle Zevin"},
            {"title": "Tomorrow: A Reese's Book Club Pick", "author": "Gabrielle Zevin"},
        ),
        (
            {"title": "Tomorrow", "author": "Gabrielle Zevin"},
            {"title": "Tomorrow: A Read with Jenna Pick", "author": "Gabrielle Zevin"},
        ),
        (
            {"title": "Tomorrow", "author": "Gabrielle Zevin"},
            {"title": "Tomorrow: An Instant New York Times Bestseller", "author": "Gabrielle Zevin"},
        ),
        (
            {"title": "Tomorrow", "author": "Gabrielle Zevin"},
            {"title": "Tomorrow: Winner of the Pulitzer Prize", "author": "Gabrielle Zevin"},
        ),
        (
            {"title": "Tomorrow", "author": "Gabrielle Zevin"},
            {"title": "Tomorrow: National Book Award Winner", "author": "Gabrielle Zevin"},
        ),
    ]
    for left, right in promo_pairs:
        assert ReadIdentityIndex.from_reads([left]).matches(right), f"Expected match: {left} vs {right}"
        assert ReadIdentityIndex.from_reads([right]).matches(left), f"Expected reverse match: {right} vs {left}"
        assert book_identity_matches(left["title"], left["author"], right["title"], right["author"])

    # Long descriptive non-article-led subtitles match bare titles in either direction
    descriptive_pairs = [
        (
            {"title": "The Devil in the White City", "author": "Erik Larson"},
            {
                "title": "The Devil in the White City: Murder, Magic, and Madness at the Fair That Changed America",
                "author": "Erik Larson",
            },
        ),
        (
            {"title": "Bad Blood", "author": "John Carreyrou"},
            {
                "title": "Bad Blood: Secrets and Lies in a Silicon Valley Startup",
                "author": "John Carreyrou",
            },
        ),
        (
            {"title": "The Mountain Is You", "author": "Brianna Wiest"},
            {
                "title": "The Mountain is You: Transforming Self-Sabotage Into Self-Mastery",
                "author": "Brianna Wiest",
            },
        ),
        (
            {"title": "Songs of the Sun Eater", "author": "Christopher Ruocchio"},
            {
                "title": "Songs of the Sun Eater: Tales From The Sun Eater Universe",
                "author": "Christopher Ruocchio",
            },
        ),
        (
            {"title": "The Devil in the White City", "author": "Erik Larson"},
            {
                "title": "The Devil in the White City: The Collected Stories",
                "author": "Erik Larson",
            },
        ),
    ]
    for left, right in descriptive_pairs:
        assert ReadIdentityIndex.from_reads([left]).matches(right), f"Expected match: {left} vs {right}"
        assert ReadIdentityIndex.from_reads([right]).matches(left), f"Expected reverse match: {right} vs {left}"
        assert WorkIdentityIndex.from_items([left]).matches(right), f"Expected work match: {left} vs {right}"
        assert WorkIdentityIndex.from_items([right]).matches(left), f"Expected reverse work match: {right} vs {left}"
        assert book_identity_matches(left["title"], left["author"], right["title"], right["author"])
        assert book_rows_match_asymmetrically(left, right)
        assert book_rows_match_asymmetrically(right, left)

    # Guardrails: short sequels, distinct subtitled series volumes, and omnibuses stay separate
    non_matches = [
        (
            {"title": "Dune", "author": "Frank Herbert"},
            {"title": "Dune: Messiah", "author": "Frank Herbert"},
        ),
        (
            {"title": "The Hunger Games", "author": "Suzanne Collins"},
            {"title": "The Hunger Games: Catching Fire", "author": "Suzanne Collins"},
        ),
        (
            {"title": "Harry Potter", "author": "J. K. Rowling"},
            {"title": "Harry Potter: Chamber of Secrets", "author": "J. K. Rowling"},
        ),
        (
            {"title": "Star Wars", "author": "Timothy Zahn"},
            {"title": "Star Wars: Heir to the Empire", "author": "Timothy Zahn"},
        ),
        (
            {"title": "Exodus: The Archimedes Engine (Archimedes Engine, #1)", "author": "Peter F. Hamilton"},
            {"title": "Exodus: The Helium Sea", "author": "Peter F. Hamilton"},
        ),
        (
            {"title": "Renegades: The Magic Awakens", "author": "Erin Hunter"},
            {"title": "Renegades: The Broken City", "author": "Erin Hunter"},
        ),
        (
            {"title": "Bad Blood", "author": "John Carreyrou"},
            {"title": "Bad Blood: The Complete Series Box Set Edition", "author": "John Carreyrou"},
        ),
        (
            {"title": "The Devil in the White City", "author": "Erik Larson"},
            {"title": "The Devil in the White City: Complete Omnibus Collection of All Works", "author": "Erik Larson"},
        ),
        (
            {"title": "The Broken Earth", "author": "N. K. Jemisin"},
            {"title": "The Broken Earth: Part Two of the Great Shattering Cycle", "author": "N. K. Jemisin"},
        ),
        (
            {"title": "The Broken Earth", "author": "N. K. Jemisin"},
            {"title": "The Broken Earth: The Complete Trilogy", "author": "N. K. Jemisin"},
        ),
        (
            {"title": "The Broken Earth", "author": "N. K. Jemisin"},
            {"title": "The Broken Earth: The Omnibus", "author": "N. K. Jemisin"},
        ),
        (
            {"title": "The Broken Earth", "author": "N. K. Jemisin"},
            {"title": "The Broken Earth: The Duology", "author": "N. K. Jemisin"},
        ),
        (
            {"title": "The Broken Earth", "author": "N. K. Jemisin"},
            {"title": "The Broken Earth: The Complete Series", "author": "N. K. Jemisin"},
        ),
        (
            {"title": "The Broken Earth", "author": "N. K. Jemisin"},
            {"title": "The Broken Earth: A Boxed Set", "author": "N. K. Jemisin"},
        ),
        (
            {"title": "The Broken Earth", "author": "N. K. Jemisin"},
            {"title": "The Broken Earth: A Box-Set", "author": "N. K. Jemisin"},
        ),
        (
            {"title": "The Wayfarers", "author": "Becky Chambers"},
            {"title": "The Wayfarers: The Complete Series", "author": "Becky Chambers"},
        ),
        (
            {"title": "The Wayfarers", "author": "Becky Chambers"},
            {"title": "The Wayfarers: A Box-Set", "author": "Becky Chambers"},
        ),
        (
            {"title": "The Wayfarers", "author": "Becky Chambers"},
            {"title": "The Wayfarers: An Omnibus", "author": "Becky Chambers"},
        ),
    ]
    for left, right in non_matches:
        assert not ReadIdentityIndex.from_reads([left]).matches(right), f"Unexpected match: {left} vs {right}"
        assert not ReadIdentityIndex.from_reads([right]).matches(left), f"Unexpected reverse match: {right} vs {left}"
        assert not WorkIdentityIndex.from_items([left]).matches(right), f"Unexpected work match: {left} vs {right}"
        assert not WorkIdentityIndex.from_items([right]).matches(left), f"Unexpected reverse work match: {right} vs {left}"
        assert not book_identity_matches(left["title"], left["author"], right["title"], right["author"])
        assert not book_identity_matches(right["title"], right["author"], left["title"], left["author"])
        assert not book_rows_match_asymmetrically(left, right)
        assert not book_rows_match_asymmetrically(right, left)


def test_discover_and_dedupe_hide_promotional_and_descriptive_subtitle_reads(database):
    from afterword_engine.quality import _dedupe_and_hide

    with transaction() as con:
        con.execute("UPDATE candidates SET status='rejected'")
        con.execute(
            "INSERT INTO reads(title,author,additional_authors,rating,source) VALUES(?,?,?,5,'goodreads_rss')",
            ("Yesteryear", "Caro Claire Burke", ""),
        )
        con.execute(
            "INSERT INTO reads(title,author,additional_authors,rating,source) VALUES(?,?,?,5,'goodreads_csv')",
            ("The Devil in the White City", "Erik Larson", ""),
        )
        con.execute(
            "INSERT INTO reads(title,author,additional_authors,rating,source) VALUES(?,?,?,5,'goodreads_csv')",
            ("Bad Blood: Secrets and Lies in a Silicon Valley Startup", "John Carreyrou", ""),
        )

    yesteryear_cid = add_candidate("Yesteryear: A GMA Book Club Pick", "Caro Claire Burke", score=98)
    devil_cid = add_candidate(
        "The Devil in the White City: Murder, Magic, and Madness at the Fair That Changed America",
        "Erik Larson",
        score=97,
    )
    bad_blood_cid = add_candidate("BAD BLOOD", "John Carreyrou", score=96)
    unseen_cid = add_candidate("In the Garden of Beasts", "Erik Larson", score=95)

    with transaction() as con:
        con.executemany(
            "UPDATE candidate_quality SET quality_status='accepted' WHERE candidate_id=?",
            [(yesteryear_cid,), (devil_cid,), (bad_blood_cid,), (unseen_cid,)],
        )

    visible_ids = {item["id"] for item in recommendation_list(status="recommended", limit=None)}
    assert visible_ids == {unseen_cid}

    with transaction() as con:
        _dedupe_and_hide(con)
        statuses = {
            row["id"]: row["status"]
            for row in con.execute(
                "SELECT id, status FROM candidates WHERE id IN (?,?,?,?)",
                (yesteryear_cid, devil_cid, bad_blood_cid, unseen_cid),
            ).fetchall()
        }

    assert statuses == {
        yesteryear_cid: "hidden",
        devil_cid: "hidden",
        bad_blood_cid: "hidden",
        unseen_cid: "recommended",
    }


def test_authorless_read_does_not_suppress_named_author_candidates_end_to_end(database):
    from afterword_engine import digest as digest_mod
    from afterword_engine import openlibrary_author_backlist as ol_backlist
    from afterword_engine import scoring as scoring_mod

    with transaction() as con:
        con.execute("UPDATE sources SET enabled=1 WHERE url='builtin://upcoming'")
        con.execute("UPDATE candidates SET status='rejected'")
        con.execute("DELETE FROM reads")
        con.execute(
            "INSERT INTO reads(title,author,rating,source) VALUES(?,?,5,'test')",
            ("Home", ""),
        )
        con.execute(
            "INSERT INTO reads(title,author,rating,source,isbn) VALUES(?,?,5,'test',?)",
            ("Exact ISBN Book", "", "9780374172541"),
        )
        con.execute(
            "INSERT INTO reads(title,author,rating,source,openlibrary_work_id) VALUES(?,?,5,'test',?)",
            ("Exact Work Book", "", "/works/OL777W"),
        )

    robinson_cid = add_candidate("Home", "Marilynne Robinson", status="new")
    morrison_cid = add_candidate("Home: A Novel", "Toni Morrison", status="new")
    isbn_match_cid = add_candidate("Exact ISBN Book", "Some Named Author", status="new")
    work_match_cid = add_candidate("Exact Work Book", "Another Named Author", status="new")
    authorless_cid = add_candidate("Home", "", status="new")

    with transaction() as con:
        con.execute(
            "UPDATE candidates SET isbn13=? WHERE id=?",
            ("9780374172541", isbn_match_cid),
        )
        con.execute(
            "UPDATE candidate_quality SET openlibrary_work_id=? WHERE candidate_id=?",
            ("/works/OL777W", work_match_cid),
        )
        con.executemany(
            "UPDATE candidate_quality SET quality_status='accepted' WHERE candidate_id=?",
            [
                (robinson_cid,),
                (morrison_cid,),
                (isbn_match_cid,),
                (work_match_cid,),
                (authorless_cid,),
            ],
        )

    class FakeEmbedder:
        name, model = "test", "authorless-e2e"

        async def embed(self, texts):
            return [[1.0, 0.0] for _ in texts]

    # 1. Scoring scores both named-author "Home" books and suppresses verified ISBN,
    #    verified work ID, and authorless-to-authorless matches.
    scored_count = asyncio.run(score_all(embedder=FakeEmbedder()))
    assert scored_count == 2
    with transaction() as con:
        statuses = {
            r["id"]: r["status"]
            for r in con.execute(
                "SELECT id, status FROM candidates WHERE id IN (?,?,?,?,?)",
                (robinson_cid, morrison_cid, isbn_match_cid, work_match_cid, authorless_cid),
            ).fetchall()
        }
    assert statuses[robinson_cid] == "recommended"
    assert statuses[morrison_cid] == "recommended"
    assert statuses[isbn_match_cid] == "new"
    assert statuses[work_match_cid] == "new"
    assert statuses[authorless_cid] == "new"

    # 2. Discover (/api/recommendations) serves both named-author "Home" books.
    visible_ids = {item["id"] for item in recommendation_list(status="recommended", limit=None)}
    assert {robinson_cid, morrison_cid}.issubset(visible_ids)

    # 3. Weekly Digest candidate filtering returns both named-author "Home" books.
    digest_config = {**digest_mod.digest_config(), "minimum_score": 0, "only_new": False}
    digest_ids = {int(item["id"]) for item in digest_mod._candidate_rows(digest_config)}
    assert {robinson_cid, morrison_cid}.issubset(digest_ids)

    # 4. Check-a-Book library status does not misclassify them as read,
    #    while verified ISBN / work ID still report library_status='read'.
    annotated = scoring_mod.annotate_catalog_matches_with_library_status(
        [
            {"title": "Home", "author": "Marilynne Robinson"},
            {"title": "Home: A Novel", "author": "Toni Morrison"},
            {
                "title": "Exact ISBN Book",
                "author": "Some Named Author",
                "isbn13": "9780374172541",
            },
            {
                "title": "Exact Work Book",
                "author": "Another Named Author",
                "openlibrary_work_id": "/works/OL777W",
            },
            {"title": "Home", "author": ""},
        ]
    )
    assert annotated[0]["library_status"] != "read"
    assert annotated[1]["library_status"] != "read"
    assert annotated[2]["library_status"] == "read"
    assert annotated[3]["library_status"] == "read"
    assert annotated[4]["library_status"] == "read"

    # 5. Author Backlist shortlists both named-author "Home" books without raising
    #    OpenLibraryBacklistConflictError.
    cid_robinson, _ = ol_backlist.shortlist_author_backlist_work(
        title="Home",
        author="Marilynne Robinson",
        first_publication_year=2008,
    )
    cid_morrison, _ = ol_backlist.shortlist_author_backlist_work(
        title="Home: A Novel",
        author="Toni Morrison",
        first_publication_year=2012,
    )
    assert cid_robinson == robinson_cid
    assert cid_morrison == morrison_cid

