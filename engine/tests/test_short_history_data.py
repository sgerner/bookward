"""Synthetic reader separation and inventory checks. No real review data."""
from collections import Counter
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from evaluate_reader_ranking import DAY_MS
from goodbooks_data import reader_key
from reader_model_data import CUTOFF
import semantic_reader_data
import short_history_data as sample


def _records(name, size, earlier):
    return [
        f"{name},{name}-story-{i},{(i % 5) + 1},{CUTOFF + (i - earlier) * DAY_MS}".encode()
        for i in range(size)
    ]


def _reader(i, size, *, same_day=False, timed=True):
    catalog, events = {}, []
    for j in range(size):
        key = f"r{i}-story-{j}"
        catalog[key] = {"title": f"Story {key}", "author": f"Author {key}"}
        day = j - int(same_day and j == size - 4)
        events.append((CUTOFF + day * DAY_MS if timed else None, key, 1 + j % 5))
    return events, catalog


@pytest.mark.parametrize("population", ["books", "kindle"])
def test_reserve_other_category_and_prior_groups(population, monkeypatch):
    root = Path("/synthetic")
    source, other = sample.AMAZON_UNFILTERED, sample.KINDLE
    if population == "kindle":
        source, other = other, source
    sizes = [
        ("short", 6, 1), ("first", 7, 4), ("last", 9, 9), ("semantic", 10, 2), ("over", 18, 1),
        ("light", 8, 5), ("recent", 8, 0), ("cross", 7, 4), ("filtered", 7, 4), ("wrong", 7, 4),
    ]
    groups = {
        source: [(s.encode(), _records(s, n, early)) for s, n, early in sizes],
        other: [(b"cross", [b""] * 5), (b"first", [b""] * 4)],
        "Books.csv.gz": [(b"filtered", [b""] * 49), (b"last", [b""] * 48)],
    }
    monkeypatch.setattr(sample, "amazon_phase", lambda key: "test" if key == "wrong" else "development")
    monkeypatch.setattr(sample, "_groups", lambda path: iter(groups[str(path.relative_to(root))]))
    for extension, keep in ((False, ("first", "last")), (True, ("semantic",))):
        counts = Counter()
        found = dict(sample._accounts(root, population, "development", counts, extension=extension))
        assert set(found) == {reader_key(s) for s in keep}
        assert counts["eligible_raw_readers"] == len(keep)


def test_no_reuse_of_any_accepted_four_target_reader():
    for size in range(7, 18):
        for same in (True, False):
            events, catalog = _reader(1, size, same_day=same)
            previous = [(b"person", events)]
            _, counts = semantic_reader_data.prepare(previous, catalog)
            accepted = sample._extension_eligible(events, catalog)
            assert accepted is (same and 10 <= size <= 12)
            assert sample._extension_eligible(events, catalog, reused=True) is (
                not same and 10 <= size <= 12
            )
            if accepted:
                assert counts["excluded_same_day_boundary"] == 1
                assert counts["usable_readers"] == 0
                _, counts = sample.prepare(previous, catalog, minimum=10, targets=sample.TARGETS)
                assert counts["usable_readers"] == 1


@pytest.mark.parametrize("extension", [False, True])
def test_blocks_preserve_target_identity_and_boundary(monkeypatch, extension, tmp_path):
    minimum = 10 if extension else 7
    raw, catalog = [], {}
    for i in range(sample.BLOCK + 2):
        events, books = _reader(i, minimum + i % 3, same_day=extension)
        if i == 0:
            # Losing this work moves the reader outside the registered range.
            books.pop(events[0][1])
        raw.append((reader_key(str(i)), events))
        catalog.update(books)
    monkeypatch.setattr(sample, "_review_metadata", lambda *_: None)
    monkeypatch.setattr(sample, "_accounts", lambda *args, **kwargs: iter(raw))
    monkeypatch.setattr(sample, "_catalog", lambda *_: catalog)
    trials, books, counts = sample.load(tmp_path, "books", "validation", extension=extension)
    assert counts["selected_blocks"] == 1
    assert counts["excluded_incomplete_block"] == 1
    pool = trials[0].pool
    assert len(pool) == len(set(pool)) == sample.BLOCK * sample.TARGETS
    assert set(pool) == {key for trial in trials for _, key, _ in trial.target}
    assert set(pool) <= books.keys()
    for t in trials:
        assert t.pool == pool and len(t.target) == 3
        assert minimum - 3 <= len(t.history) <= minimum - 1
        assert t.history[-1][0] // DAY_MS < t.target[0][0] // DAY_MS
        assert not set(pool).intersection(k for _, k, _ in t.history)


def test_bookcrossing_is_explicit_test_only(tmp_path, monkeypatch):
    import evaluate_reader_ranking as ranking

    monkeypatch.setattr(ranking, "_verify_release", lambda *_: None)
    with pytest.raises(ValueError, match="reserved"):
        sample.load(tmp_path, "crossing", "validation")
    sizes = [6, 7, 17, 18, 49] + [9, 13] * (sample.BLOCK - 1)
    votes, books = ["reader,work,rating"], ["ISBN,Book-Title,Book-Author"]
    for i, size in enumerate(sizes):
        for j in range(size):
            key = f"reader{i}work{j}"
            votes.append(f"{i},{key},9")
            books.append(f"{key},Story {key},Writer {key}")
        votes.append(f"{i},extra,0")
    (tmp_path / "Ratings.csv").write_text("\n".join(votes) + "\n")
    (tmp_path / "Books.csv").write_text("\n".join(books) + "\n")
    for extension, expected in ((False, {4, 6}), (True, {9})):
        trials, _, counts = sample.load(tmp_path, "crossing", "test", extension=extension)
        assert counts["selected_raw_readers"] == len(trials) == sample.BLOCK
        assert {len(t.history) for t in trials} == expected
        assert all(stamp is None and rating == 4.5 for t in trials for stamp, _, rating in t.history + t.target)


def test_reject_capped_validation_and_test(tmp_path):
    for phase in ("validation", "test"):
        with pytest.raises(ValueError, match="limit"):
            sample.load(tmp_path, "books", phase, raw_limit=1)
