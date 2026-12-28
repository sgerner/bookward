import asyncio
import threading

from afterword_engine.associations import run_association_provider, select_seed_reads
from afterword_engine.association_sources.google_books import GoogleBooksAssociatedProvider
from afterword_engine.association_sources.librarything import LibraryThingProvider
from afterword_engine.database import initialize, row


def test_latest_entry_controls_each_work_without_reordering_distinct_favorites():
    reads = [
        {"id": 1, "title": "Old favorite", "author": "One", "rating": 5, "read_at": "2020-01-01"},
        {"id": 2, "title": "Old favorite", "author": "One", "rating": 1, "read_at": "2024-01-01"},
        {"id": 3, "title": "Withdrawn", "author": "Two", "rating": 5, "read_at": "2020-01-01"},
        {"id": 4, "title": "Withdrawn", "author": "Two", "rating": None, "read_at": "2024-01-01"},
        {"id": 5, "title": "Undated", "author": "Three", "rating": 5},
        {"id": 6, "title": "Older", "author": "Four", "rating": 5, "read_at": "2021-01-01"},
        {"id": 7, "title": "Newer", "author": "Five", "rating": 5, "read_at": "2025-01-01"},
        {"id": 8, "title": "Excluded", "author": "Six", "rating": 5,
         "read_at": "2026-01-01", "exclude_from_recommendations": True},
        {"id": 10, "title": "Same day", "author": "Seven", "rating": 5, "read_at": "2023-01-01"},
        {"id": 9, "title": "Same day", "author": "Seven", "rating": 2, "read_at": "2023-01-01"},
    ]
    assert [r["id"] for r in select_seed_reads(reads, max_seeds=2)] == [5, 6]
    assert [r["id"] for r in select_seed_reads(list(reversed(reads)), max_seeds=2)] == [5, 6]
    assert [r["id"] for r in select_seed_reads(reads)] == [5, 6, 7]


def test_librarything_applies_isbn_after_latest_work_and_before_both_caps(monkeypatch):
    class Client:
        def __init__(self):
            self.calls = []

        async def recommendations(self, isbns, **kwargs):
            self.calls.append(list(isbns))
            return {"request": [], "recommendations": [
                {"work": "already-read", "isbns": ["9784444444444"]},
                {"work": "new-work", "isbns": ["9785555555555"]},
            ]}

    client = Client()
    provider = LibraryThingProvider("unused", client=client, max_seeds=2, max_per_author=1)
    reads = [
        {"id": 1, "title": "No ISBN", "author": "A", "rating": 5, "read_at": "2025-01-01"},
        {"id": 2, "title": "A valid", "author": "A", "rating": 5,
         "read_at": "2025-01-04", "isbn": "9781111111111"},
        {"id": 3, "title": "Stale", "author": "B", "rating": 5,
         "read_at": "2020-01-01", "isbn": "9782222222222"},
        {"id": 4, "title": "Stale", "author": "B", "rating": None, "read_at": "2025-01-03"},
        {"id": 5, "title": "B valid", "author": "B", "rating": 4,
         "read_at": "2024-01-01", "isbn": "9783333333333"},
        {"id": 6, "title": "Private read", "author": "C", "rating": None,
         "exclude_from_recommendations": True},
        {"id": 7, "title": "Missing latest ISBN", "author": "E", "rating": 5,
         "read_at": "2021-01-01", "isbn": "9786666666666"},
        {"id": 8, "title": "Missing latest ISBN", "author": "E", "rating": 5,
         "read_at": "2025-02-01"},
    ]

    async def metadata(isbn):
        if isbn == "9784444444444":
            return "Private read", "C", "/works/OL4W"
        return "New book", "D", "/works/OL5W"

    monkeypatch.setattr(provider, "_metadata_for_isbn", metadata)
    results = asyncio.run(provider.collect(reads))
    assert client.calls == [["9781111111111", "9783333333333"]]
    assert [item.title for item in results] == ["New book"]


def test_later_low_rating_with_only_an_isbn_suppresses_a_favorite():
    older = {
        "id": 1, "title": "A Botanist", "author": "A. Field", "rating": 5,
        "read_at": "2021-01-01", "isbn": "0-306-40615-2",
    }
    newer = {
        "id": 2, "title": "Reprint", "author": "", "rating": 1,
        "read_at": "2024-01-01", "isbn": "9780306406157",
    }
    assert select_seed_reads([older, newer]) == []
    assert select_seed_reads([newer, older]) == []


def test_provider_run_reports_provider_selected_seed_count(monkeypatch):
    initialize(seed_demo=False)
    reads = [
        {"id": i, "title": f"Book {i}", "author": f"Author {i}", "rating": 5}
        for i in range(1, 8)
    ]
    provider = GoogleBooksAssociatedProvider(max_seeds=2)
    select = provider.select_seeds
    event_loop_thread = threading.get_ident()

    def select_in_worker(items):
        assert threading.get_ident() != event_loop_thread
        return select(items)

    monkeypatch.setattr(provider, "select_seeds", select_in_worker)

    async def no_volume(_read):
        return None

    provider._find_volume = no_volume
    result = asyncio.run(run_association_provider(provider, reads, persist=False))
    assert result.seeds == 2
    assert row("SELECT seed_count FROM association_runs WHERE id=?", (result.id,))["seed_count"] == 2
