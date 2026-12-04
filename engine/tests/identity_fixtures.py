"""Shared identity test fixtures for read reconciliation, serving, attribution, and ranking.

Covers the four canonical identity boundary categories:
1. Verified vs. stale work IDs (including decoupled Open Library work IDs on non-OL
   providers, publication_work_id, stale read_metadata hashes, and unverified v6 ISBNs).
2. Neighboring series installments (article-led subtitled installments, standalone and
   omnibus sequels sharing a prefix, and numbered series volumes).
3. Alternate editions (omitted/added subtitles, audiobook/deluxe format suffixes,
   redundant Volume 1 series suffixes, and shared checksum-valid ISBNs).
4. Coauthors (structured ``additional_authors`` vs inline ``&``/``,`` credits, plus
   asymmetric single-author and solo/co-authored adaptation guardrails).
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from afterword_engine.identity import read_metadata_identity_hash

VERIFIED_SOLENOID_WORK_ID = "/works/OL24321999W"
VERIFIED_DUNE_WORK_ID = "/works/OL893415W"
VERIFIED_GOOD_OMENS_WORK_ID = "/works/OL262458W"
STALE_DISPOSSESSED_WORK_ID = "/works/OL59864W"
SHARED_TRANSLATION_ISBN13 = "9780140449136"


def make_verified_and_stale_work_id_rows() -> dict[str, Any]:
    """Return in-memory read, read_metadata, and candidate dicts for verified vs stale work IDs."""

    verified_read = {
        "id": 101,
        "title": "Solenoid",
        "author": "Mircea Cărtărescu",
        "additional_authors": "",
        "isbn": "9781646052028",
        "openlibrary_work_id": "",
        "rating": 2.0,
        "read_at": "2023-05-10",
        "source": "goodreads_csv",
    }
    verified_read_newer_edition = {
        "id": 102,
        "title": "Solenoid (Translated Edition)",
        "author": "Sean Cotter",
        "additional_authors": "",
        "isbn": "9780241998076",
        "openlibrary_work_id": VERIFIED_SOLENOID_WORK_ID,
        "rating": 5.0,
        "read_at": "2026-03-18",
        "source": "goodreads_csv",
    }
    stale_before_edit = {
        "id": 103,
        "title": "The Dispossessed",
        "author": "Ursula K. Le Guin",
        "additional_authors": "",
        "isbn": "9780061054884",
        "openlibrary_work_id": "",
    }
    stale_read_current = {
        "id": 103,
        "title": "The Left Hand of Darkness",
        "author": "Ursula K. Le Guin",
        "additional_authors": "",
        "isbn": "9780441478125",
        "openlibrary_work_id": "",
        "rating": 1.0,
        "read_at": "2026-04-02",
        "source": "goodreads_csv",
    }
    read_metadata_rows = [
        {
            "read_id": verified_read["id"],
            "verified_work_id": VERIFIED_SOLENOID_WORK_ID,
            "identity_provider": "openlibrary",
            "identity_provider_id": VERIFIED_SOLENOID_WORK_ID,
            "identity_hash": read_metadata_identity_hash(verified_read),
        },
        {
            "read_id": stale_read_current["id"],
            "verified_work_id": STALE_DISPOSSESSED_WORK_ID,
            "identity_provider": "openlibrary",
            "identity_provider_id": STALE_DISPOSSESSED_WORK_ID,
            "identity_hash": read_metadata_identity_hash(stale_before_edit),
        },
    ]
    return {
        "verified_read": verified_read,
        "verified_read_newer_edition": verified_read_newer_edition,
        "stale_read_current": stale_read_current,
        "stale_before_edit": stale_before_edit,
        "read_metadata_rows": read_metadata_rows,
        "matching_decoupled_candidate": {
            "id": 201,
            "title": "Solenoid: English Omnibus",
            "author": "M. Cartarescu & Sean Cotter",
            "quality_provider": "google_books",
            "quality_work_id": "gb-solenoid-vol",
            "quality_openlibrary_work_id": VERIFIED_SOLENOID_WORK_ID,
            "quality_isbn_verified": 1,
        },
        "matching_publication_work_candidate": {
            "id": 202,
            "title": "Solenoid (UK Edition)",
            "author": "Catalog Byline",
            "publication_work_id": f"openlibrary:{VERIFIED_SOLENOID_WORK_ID}",
        },
        "stale_work_unrelated_candidate": {
            "id": 203,
            "title": "The Dispossessed: An Ambiguous Utopia",
            "author": "Ursula K. Le Guin",
            "quality_provider": "openlibrary",
            "quality_work_id": STALE_DISPOSSESSED_WORK_ID,
            "quality_openlibrary_work_id": STALE_DISPOSSESSED_WORK_ID,
            "quality_isbn_verified": 1,
        },
        "unverified_v6_isbn_candidate": {
            "id": 204,
            "title": "Unrelated Companion Volume",
            "author": "Different Author",
            "quality_isbn13": SHARED_TRANSLATION_ISBN13,
            "quality_isbn_verified": 0,
        },
    }


NEIGHBORING_SERIES_INSTALLMENT_FIXTURES: dict[str, Any] = {
    "article_subtitled": {
        "book_one": {
            "id": 301,
            "title": "The Dark Tower: The Gunslinger",
            "author": "Stephen King",
            "rating": 5.0,
            "read_at": "2025-01-15",
        },
        "book_two": {
            "id": 302,
            "title": "The Dark Tower: The Drawing of the Three",
            "author": "Stephen King",
            "rating": 2.0,
            "read_at": "2025-02-15",
        },
        "book_three": {
            "id": 303,
            "title": "The Dark Tower: The Waste Lands",
            "author": "Stephen King",
            "rating": 4.0,
            "read_at": "2025-03-15",
        },
        "broken_earth_three": {
            "id": 304,
            "title": "The Broken Earth: The Stone Sky",
            "author": "N. K. Jemisin",
        },
        "broken_earth_two": {
            "id": 305,
            "title": "The Broken Earth: The Obelisk Gate",
            "author": "N. K. Jemisin",
        },
    },
    "prefix_sequels_and_omnibuses": {
        "dune": {
            "id": 311,
            "title": "Dune",
            "author": "Frank Herbert",
            "isbn": "9780441172719",
            "rating": 5.0,
        },
        "dune_messiah": {
            "id": 312,
            "title": "Dune Messiah",
            "author": "Frank Herbert",
            "rating": 1.0,
        },
        "dune_colon_messiah": {
            "id": 313,
            "title": "Dune: Messiah",
            "author": "Frank Herbert",
            "rating": 1.0,
        },
        "dune_omnibus": {
            "id": 314,
            "title": "Dune / Dune Messiah",
            "author": "Frank Herbert",
            "rating": 1.0,
        },
    },
    "numbered_volumes": {
        "heartstopper_v1_read": {
            "id": 321,
            "title": "Heartstopper, Volume 1",
            "author": "Alice Oseman",
            "rating": 2.0,
        },
        "heartstopper_v1_candidate": {
            "id": 322,
            "title": "Heartstopper (Heartstopper, #1)",
            "author": "Alice Oseman",
            "rating": 2.0,
        },
        "heartstopper_v2": {
            "id": 323,
            "title": "Heartstopper (Heartstopper, #2)",
            "author": "Alice Oseman",
            "rating": 5.0,
        },
        "heartstopper_v3_audio": {
            "id": 324,
            "title": "Heartstopper: Heartstopper, Book 3 (Unabridged)",
            "author": "Alice Oseman",
            "rating": 5.0,
        },
        "expanse_v3": {
            "id": 325,
            "title": "The Expanse: Books, Book 3",
            "author": "James S. A. Corey",
            "rating": 5.0,
        },
    },
}


ALTERNATE_EDITION_FIXTURES: dict[str, Any] = {
    "piranesi": {
        "base": {
            "id": 401,
            "title": "Piranesi",
            "author": "Susanna Clarke",
            "isbn": "9781635575637",
            "rating": 1.0,
            "read_at": "2026-06-01",
        },
        "novel_subtitle": {
            "id": 402,
            "title": "Piranesi: A Novel",
            "author": "Susanna Clarke",
        },
        "unabridged_audio": {
            "id": 403,
            "title": "Piranesi (Unabridged)",
            "author": "Susanna Clarke",
            "isbn": "9781526622426",
            "rating": 5.0,
            "read_at": "2021-01-15",
        },
    },
    "shirer_history": {
        "bare_read": {
            "id": 411,
            "title": "The Rise and Fall of the Third Reich",
            "author": "William L. Shirer",
            "rating": 4.0,
            "read_at": "2026/02/10",
        },
        "subtitled_candidate": {
            "id": 412,
            "title": "The Rise and Fall of the Third Reich: A History of Nazi Germany",
            "author": "William L. Shirer",
        },
    },
    "gunslinger_editions": {
        "unabridged": {
            "id": 421,
            "title": "The Dark Tower: The Gunslinger (Unabridged)",
            "author": "Stephen King",
        },
        "deluxe": {
            "id": 422,
            "title": "The Dark Tower: The Gunslinger: Deluxe Edition",
            "author": "Stephen King",
        },
    },
    "series_book_one": {
        "red_rising_read": {"id": 431, "title": "Red Rising", "author": "Pierce Brown"},
        "red_rising_series": {
            "id": 432,
            "title": "Red Rising (Red Rising)",
            "author": "Pierce Brown",
        },
        "dune_book_one": {
            "id": 433,
            "title": "Dune (Dune Chronicles, Book One)",
            "author": "Frank Herbert",
        },
    },
    "isbn_translation": {
        "foreign_read": {
            "id": 441,
            "title": "Original Foreign Title",
            "author": "Original Writer",
            "isbn": SHARED_TRANSLATION_ISBN13,
            "rating": 5.0,
            "read_at": "2026/02/14",
        },
        "translated_candidate": {
            "id": 442,
            "title": "Translated Edition Title",
            "author": "Catalog Translator",
            "quality_isbn13": SHARED_TRANSLATION_ISBN13,
            "quality_isbn_verified": 1,
        },
    },
}


COAUTHOR_FIXTURES: dict[str, Any] = {
    "good_omens": {
        "structured_read": {
            "id": 501,
            "title": "Good Omens",
            "author": "Neil Gaiman",
            "additional_authors": "Terry Pratchett",
            "isbn": "9780060853983",
            "rating": 4.0,
            "read_at": "2026/02/12",
        },
        "reversed_ampersand_candidate": {
            "id": 502,
            "title": "Good Omens",
            "author": "Terry Pratchett & Neil Gaiman",
        },
        "secondary_only_candidate": {
            "id": 503,
            "title": "Good Omens",
            "author": "Terry Pratchett",
        },
        "solo_script_adaptation": {
            "id": 504,
            "title": "Good Omens: The Script Book",
            "author": "Neil Gaiman",
            "rating": 1.0,
        },
    },
    "time_war": {
        "structured_read": {
            "id": 511,
            "title": "This Is How You Lose the Time War",
            "author": "Amal El-Mohtar",
            "additional_authors": "Max Gladstone",
            "rating": 1.0,
            "read_at": "2020-05-01",
        },
        "subtitled_ampersand_edition": {
            "id": 512,
            "title": "This Is How You Lose the Time War: The Letters of Red and Blue",
            "author": "Max Gladstone & Amal El-Mohtar",
            "rating": 5.0,
            "read_at": "2026-04-10",
        },
        "comma_unabridged_edition": {
            "id": 513,
            "title": "This Is How You Lose the Time War (Unabridged)",
            "author": "Amal El-Mohtar, Max Gladstone",
        },
        "solo_stage_adaptation": {
            "id": 514,
            "title": "This Is How You Lose the Time War: The Stage Adaptation",
            "author": "Amal El-Mohtar",
            "rating": 1.0,
        },
    },
    "asymmetric_and_mashup_guards": {
        "secondary_only_read": {
            "id": 521,
            "title": "Dune",
            "author": "Brian Herbert",
            "additional_authors": "",
        },
        "primary_only_candidate": {
            "id": 522,
            "title": "Dune",
            "author": "Frank Herbert",
        },
        "inline_both_candidate": {
            "id": 523,
            "title": "Dune",
            "author": "Frank Herbert & Brian Herbert",
        },
        "solo_classic_read": {
            "id": 524,
            "title": "Pride and Prejudice",
            "author": "Jane Austen",
        },
        "coauthored_zombie_mashup": {
            "id": 525,
            "title": "Pride and Prejudice: The Complete Novel, with Zombies",
            "author": "Jane Austen & Seth Grahame-Smith",
        },
    },
}


def clone_fixture(row: dict[str, Any], **overrides: Any) -> dict[str, Any]:
    """Return a deep copy of ``row`` with ``overrides`` applied."""

    copied = deepcopy(row)
    copied.update(overrides)
    return copied
