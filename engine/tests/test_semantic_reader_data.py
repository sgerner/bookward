"""Synthetic checks for the short-history semantic study sampler."""
from collections import Counter
import heapq
from pathlib import Path
import sys

import pytest

from afterword_engine.identity import BookRowIdentityMatcher
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import catalog_confidence_data
import semantic_reader_data as data
from evaluate_reader_ranking import amazon_phase
from goodbooks_data import reader_key


def _records(name, count, earlier):
    return [
        f"{name},{name}-book-{i},4,{data.CUTOFF + (i - earlier) * data.DAY_MS}".encode()
        for i in range(count)
    ]


def _examples(size, *, events_per_reader=10):
    histories, catalog = [], {}
    for reader in range(size):
        events = []
        for index in range(events_per_reader):
            key = f"reader-{reader}-book-{index}"
            catalog[key] = {"title": f"Title {key}", "author": f"Author {key}"}
            events.append((data.CUTOFF + (index - 2) * data.DAY_MS + reader, key, 1 + index % 5))
        histories.append((reader_key(f"reader-{reader}"), events))
    return histories, catalog


@pytest.mark.parametrize("count,earlier,expected", [
    (9, 1, False), (10, 0, False), (10, 1, True), (17, 4, True),
    (10, 5, False), (17, 16, False), (10, 10, True), (17, 17, True),
    (18, 18, False),
])
def test_raw_eligibility_excludes_old_cohorts(count, earlier, expected):
    records = _records("a", count, earlier)
    selected = data.eligible(records)
    assert (selected is not None) is expected
    if selected is not None:
        assert selected == data.eligible(records[::-1])
        assert catalog_confidence_data.eligible(records, "books") is None
        assert catalog_confidence_data.eligible(records, "kindle") is None
        assert catalog_confidence_data.eligible(records, "cold-books") is None
        assert 0 < earlier and not 5 <= earlier < count


def test_tied_event_order_uses_book_hash_not_input_order_or_rating():
    records = [f"u,{book},{rating},{data.CUTOFF - 1}".encode() for book, rating in
               [(f"book-{i}", 1 + i % 5) for i in range(10)]]
    events = data.eligible(records)
    assert [key for _, key, _ in events] == sorted((f"book-{i}" for i in range(10)), key=reader_key)
    flipped = [line.replace(b",1,", b",5,") for line in records]
    assert [key for _, key, _ in data.eligible(flipped)] == [key for _, key, _ in events]


def test_cross_source_exclusions_and_phase_partition(monkeypatch):
    directory = Path("/synthetic")
    groups = {
        "Books.csv.gz": [(b"filtered17", [b"x"] * 17), (b"filtered18", [b"x"] * 18)],
        data.AMAZON_UNFILTERED: [(b"book18", [b"x"] * 18), (b"book17", [b"x"] * 17)],
        data.KINDLE: [(b"kindle5", [b"x"] * 5), (b"kindle6", [b"x"] * 6)],
    }
    monkeypatch.setattr(data, "_groups", lambda path: iter(groups[str(path.relative_to(directory))]))
    counts = Counter()
    books_excluded = data._cross_exclusions(directory, kindle=False, counts=counts)
    assert books_excluded == {b"filtered18", b"book18", b"kindle6"}
    assert counts["excluded_accounts_union"] == 3
    kindle_excluded = data._cross_exclusions(directory, kindle=True, counts=Counter())
    assert kindle_excluded == {b"filtered18", b"book18"}
    assert {amazon_phase(f"reader-{i}") for i in range(1000)} == set(data.PHASES)


@pytest.mark.parametrize("population", data.POPULATIONS)
def test_medium_study_reserves_prior_populations_and_global_inventory(monkeypatch, population):
    directory = Path("/synthetic")
    target, other = data.KINDLE, data.AMAZON_UNFILTERED
    if population == "books":
        target, other = other, target
    # 2019 inventory membership must include reviews by other accounts
    # even if those accounts cannot join this phase or this comparison.
    prior = [
        f"other,{user}-book-{i},1,{data.START}".encode()
        for user, end in (("ok", 17), ("inventory", 18)) for i in range(10, end)
    ]
    prior.append(f"other,ok-book-17,1,{data.START - 1}".encode())
    rows = [
        (name.encode(), _records(name, size, earlier))
        for name, size, earlier in (
            ("ok", 18, 10), ("large", 28, 20), ("inventory", 18, 10), ("different", 18, 10),
            ("short", 17, 9), ("long", 29, 20), ("recent", 18, 9), ("early", 18, 11),
            ("filtered", 18, 10), ("overlap", 18, 10),
        )
    ]
    groups = {
        target: [*rows, (b"other", prior)],
        other: [(b"overlap", [b""] * 5), (b"ok", [b""] * 4)],
        "Books.csv.gz": [(b"filtered", [b""] * 49)],
    }
    monkeypatch.setattr(data, "_groups", lambda path: iter(groups[str(path.relative_to(directory))]))
    monkeypatch.setattr(data, "amazon_phase", lambda k: "test" if k == "different" else "development")
    counts = Counter()
    histories = list(data._medium_histories(directory, population, "development", counts))
    assert [key for key, _ in histories] == [reader_key("ok"), reader_key("large")]
    assert counts["excluded_cross_account"] == 2
    assert counts["excluded_prior_study"] == 2
    assert counts["excluded_earlier_inventory"] == 1
    assert counts["excluded_phase"] == 1
    for _, records in rows[:2]:
        assert data.eligible(records) is None
        assert catalog_confidence_data.eligible(records, population) is None


def test_medium_sample_requires_eighteen_distinct_after_catalog_join():
    histories, catalog = _examples(13, events_per_reader=18)
    del catalog[histories[0][1][0][1]]
    trials, counts = data.prepare(histories, catalog, minimum=18)
    assert counts["excluded_insufficient_distinct"] == 1
    assert len(trials) == 12
    assert all(len(t.history) == 14 and len(t.target) == 4 for t in trials)


@pytest.mark.parametrize("identity", ["title", "isbn"])
def test_block_rejects_cross_reader_collisions_in_both_directions_and_targets(identity):
    histories, catalog = _examples(15)
    # New target matches an earlier history; new history matches an earlier
    # target; then two targets match. Each independently excludes the reader.
    if identity == "title":
        catalog["reader-1-book-6"] = dict(catalog["reader-0-book-0"])
        catalog["reader-2-book-0"] = dict(catalog["reader-0-book-6"])
        catalog["reader-3-book-6"] = dict(catalog["reader-0-book-6"])
    else:
        for key in ("reader-0-book-0", "reader-1-book-6"):
            catalog[key]["isbn13"] = "9780306406157"
        for key in ("reader-0-book-6", "reader-2-book-0", "reader-3-book-6"):
            catalog[key]["isbn13"] = "9780140328721"
    trials, counts = data.prepare(histories, catalog)
    assert counts["excluded_cross_reader_collision"] == 3
    assert counts["selected_blocks"] == 1
    assert len(trials) == 12
    assert [trial.history[0][1] for trial in trials] == [
        f"reader-{index}-book-0" for index in (0, *range(4, 15))
    ]
    pool = trials[0].pool
    assert len(pool) == len(set(pool)) == 48
    assert pool == sorted(pool, key=reader_key)
    assert all(trial.pool == pool and len(trial.history) == 6 and len(trial.target) == 4 for trial in trials)
    unique = BookRowIdentityMatcher()
    for key in pool:
        assert not unique.matches(catalog[key])
        unique.add(catalog[key])
    for trial in trials:
        history = BookRowIdentityMatcher(catalog[key] for _, key, _ in trial.history)
        assert not any(history.matches(catalog[key]) for key in pool)


def test_deduplication_boundary_and_incomplete_block():
    histories, catalog = _examples(14)
    catalog["reader-0-book-1"] = dict(catalog["reader-0-book-0"])
    history = histories[1][1]
    t, key, rating = history[-4]
    history[-4] = (history[-5][0] + 1, key, rating)
    trials, counts = data.prepare(histories, catalog)
    assert counts["excluded_insufficient_distinct"] == 1
    assert counts["excluded_same_day_boundary"] == 1
    assert counts["selected_readers"] == 12 and len(trials) == 12
    _, counts = data.prepare(histories[:-1], catalog)
    assert counts["excluded_incomplete_block"] == 11


def test_account_guards_are_applied_before_selecting_either_population(monkeypatch):
    directory = Path("/synthetic")
    names = ("filtered", "other-books", "other-kindle", "eligible", "other-phase", "light")
    groups = {
        "Books.csv.gz": [(b"filtered", [b"x"] * 18)],
        data.AMAZON_UNFILTERED: [
            (name.encode(), _records(name, 18 if name == "other-books" else 10,
                                     5 if name == "light" else 1))
            for name in names
        ],
        data.KINDLE: [
            (name.encode(), _records(name, 10 if name != "other-kindle" else 6, 1))
            for name in ("other-kindle", "filtered", "other-books", "eligible")
        ],
    }
    monkeypatch.setattr(data, "_groups", lambda path: iter(groups[str(path.relative_to(directory))]))
    monkeypatch.setattr(data, "amazon_phase", lambda name: "test" if name == "other-phase" else "development")
    books_counts, kindle_counts = Counter(), Counter()
    books = list(data._histories(directory, "books", "development", books_counts))
    kindle = list(data._histories(directory, "kindle", "development", kindle_counts))
    assert books == []  # Cross-category readers are reserved for Kindle.
    assert [key for key, _ in kindle] == [reader_key("eligible")]
    assert books_counts["excluded_cross_account"] == 3
    assert books_counts["excluded_raw_size"] == 1
    assert books_counts["excluded_phase"] == 1
    assert books_counts["excluded_prior_study"] == 1
    assert kindle_counts["excluded_cross_account"] == 2


def test_selection_is_hash_ordered_before_raw_limit_and_supports_all_phases(monkeypatch):
    directory = Path("/synthetic")
    names = [f"reader-{index}" for index in range(120)]
    groups = {
        "Books.csv.gz": [],
        data.AMAZON_UNFILTERED: [(name.encode(), _records(name, 10, 1)) for name in names],
        data.KINDLE: [],
    }
    monkeypatch.setattr(data, "_groups", lambda path: iter(groups[str(path.relative_to(directory))]))
    monkeypatch.setattr(data, "_review_metadata", lambda root, kindle: root / "metadata")
    monkeypatch.setattr(data, "_catalog", lambda path, wanted: {
        key: {"title": f"Title {key}", "author": f"Author {key}"} for key in wanted
    })
    for phase in data.PHASES:
        expected = heapq.nsmallest(20, (reader_key(name) for name in names if amazon_phase(name) == phase))
        counts = Counter()
        histories = heapq.nsmallest(20, data._histories(directory, "books", phase, counts))
        assert [identifier for identifier, _ in histories] == expected
        trials, catalog, diagnostics = data.load(directory, "books", phase, raw_limit=20)
        direct_catalog = {key: {"title": f"Title {key}", "author": f"Author {key}"}
                          for _, events in histories for _, key, _ in events}
        expected_trials, _ = data.prepare(histories, direct_catalog)
        assert trials == expected_trials
        assert diagnostics["eligible_raw_readers"] == len([n for n in names if amazon_phase(n) == phase])
        assert diagnostics["selected_raw_readers"] == min(20, diagnostics["eligible_raw_readers"])
        assert diagnostics["excluded_raw_limit"] == diagnostics["eligible_raw_readers"] - len(histories)
        assert set(catalog) == {k for t in trials for k in t.pool} | {k for t in trials for _, k, _ in t.history}
        _, _, unlimited = data.load(directory, "books", phase)
        assert unlimited["selected_raw_readers"] == diagnostics["eligible_raw_readers"]
        assert unlimited["excluded_raw_limit"] == 0
    with pytest.raises(ValueError):
        data.load(directory, "books", "wrong")
    with pytest.raises(ValueError):
        data.load(directory, "wrong", "development")
    with pytest.raises(ValueError):
        data.load(directory, "books", "development", raw_limit=-1)
