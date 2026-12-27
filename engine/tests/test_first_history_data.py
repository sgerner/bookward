"""Synthetic first-history selection tests; no real review data."""
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from evaluate_reader_ranking import DAY_MS
from goodbooks_data import reader_key
from reader_model_data import CUTOFF
import first_history_data as sample


def _rows(name, days, rating=3):
    return [f"{name},{name}-work-{i},{rating},{CUTOFF + day * DAY_MS}".encode()
            for i, day in enumerate(days)]


def _days(size):
    return {3: [-4, -3, -2], 4: [-5, -4, -3, -2],
            5: [-5, -4, -3, -2, -2], 6: [-6, -5, -4, -3, -2, -1]}[size]


def _setup(monkeypatch, source, *, population="books", other=(), filtered=(), books=None):
    focal = sample.AMAZON_UNFILTERED if population == "books" else sample.KINDLE
    cross = sample.KINDLE if population == "books" else sample.AMAZON_UNFILTERED
    groups = {focal: source, cross: other, "Books.csv.gz": filtered}
    monkeypatch.setattr(sample, "_groups", lambda path: iter(groups[str(path.relative_to(Path('/synthetic')))]))
    monkeypatch.setattr(sample, "amazon_phase", lambda _: "development")
    calls = []
    monkeypatch.setattr(sample, "_review_metadata", lambda directory, kindle: calls.append((directory, kindle)) or "meta")
    def catalog(path, wanted):
        calls.append((path, set(wanted)))
        return {key: (books or {}).get(key, {"title": f"Title {key}", "author": f"Author {key}"}) for key in wanted
                if books is None or key in books}
    monkeypatch.setattr(sample, "_catalog", catalog)
    return calls


@pytest.mark.parametrize("size,days,expected", [
    (3, [-4, -3, -3], True), (3, [-4, -4, -3], False),
    (4, [-5, -4, -3, -3], True), (4, [-5, -4, -4, -3], False),
    (5, [-5, -4, -3, -2, -2], True), (5, [-5, -4, -3, -2, -1], False),
    (5, [-5, -4, -3, -3, -3], False), (6, [-6, -5, -4, -3, -2, -1], True),
    (6, [-6, -5, -4, -3, -2, 1], False), (6, [1, 2, 3, 4, 5, 6], False),
    (6, [-6, -5, -4, -4, -2, -1], False),
])
def test_day_and_previous_study_guards(size, days, expected):
    assert len(days) == size
    assert sample._eligible(_rows("reader", days)) is expected


@pytest.mark.parametrize("population", ["books", "kindle"])
def test_hash_cap_precedes_exclusions_and_does_not_backfill(monkeypatch, population):
    names = sorted((f"reader{i}" for i in range(5)), key=reader_key)
    source = [(name.encode(), _rows(name, _days(3))) for name in reversed(names)]
    cross = [(names[0].encode(), [b"any-row"])]
    filtered = [(names[1].encode(), [b"row"] * 48), (names[2].encode(), [b"row"] * 49)]
    calls = _setup(monkeypatch, source, population=population, other=cross, filtered=filtered)
    panels, catalog = sample.load(Path("/synthetic"), population, "development", raw_limit=3)
    counts = panels[3][1]
    assert counts["eligible_before_cap"] == 5
    assert counts["selected_before_exclusions"] == 3
    assert counts["excluded_raw_cap"] == counts["excluded_other_or_filtered"] == 2
    assert counts["selected_raw_readers"] == 1
    assert calls[0] == (Path("/synthetic"), population == "kindle")
    assert calls[1] == ("meta", {f"{names[1]}-work-{i}" for i in range(3)})
    assert not catalog


def test_development_cap_is_after_exclusion_and_per_size(monkeypatch):
    source = [(f"{size}-reader{i}".encode(), _rows(f"{size}-reader{i}", _days(size)))
              for size in (3, 4) for i in range(5)]
    first = min((name for name, _ in source if name.startswith(b"3-")), key=lambda name: reader_key(name.decode()))
    _setup(monkeypatch, source, other=[(first, [b"row"])])
    monkeypatch.setattr(sample, "DEVELOPMENT_KEEP", 2)
    panels, _ = sample.load(Path("/synthetic"), "books", "development")
    assert panels[3][1]["excluded_other_or_filtered"] == 1
    assert panels[3][1]["excluded_development_cap"] == 2
    assert panels[4][1]["excluded_development_cap"] == 3
    assert panels[3][1]["selected_raw_readers"] == panels[4][1]["selected_raw_readers"] == 2


def test_phase_and_limit_validation(monkeypatch):
    _setup(monkeypatch, [])
    for population, phase, limit in [("bad", "development", 0), ("books", "bad", 0),
                                      ("books", "development", -1), ("books", "validation", 1),
                                      ("books", "test", 1), ("books", "development", 48001)]:
        with pytest.raises(ValueError):
            sample.load(Path("/synthetic"), population, phase, raw_limit=limit)
    source = [(name.encode(), _rows(name, _days(3))) for name in ("yes", "no")]
    _setup(monkeypatch, source)
    monkeypatch.setattr(sample, "amazon_phase", lambda name: "development" if name == "yes" else "validation")
    panels, _ = sample.load(Path("/synthetic"), "books", "development")
    assert panels[3][1]["eligible_before_cap"] == 1


def test_complete_blocks_and_rating_independence(monkeypatch):
    source = [(f"{size}-{i}".encode(), _rows(f"{size}-{i}", _days(size), rating=1 + i % 5))
              for size in sample.SIZES for i in range(sample.BLOCK)]
    calls = _setup(monkeypatch, source)
    panels, catalog = sample.load(Path("/synthetic"), "books", "development")
    altered = [(name, [row.rsplit(b",", 2)[0] + b",5," + row.rpartition(b",")[2] for row in rows])
               for name, rows in reversed(source)]
    _setup(monkeypatch, altered)
    changed, changed_catalog = sample.load(Path("/synthetic"), "books", "development")
    assert len(calls) == 2 and catalog == changed_catalog
    def identity(trials):
        return [(t.pool, [key for _, key, _ in t.history], [key for _, key, _ in t.target]) for t in trials]
    assert set(panels) == set(sample.SIZES)
    for size in sample.SIZES:
        trials, counts = panels[size]
        assert len(trials) == counts["selected_readers"] == sample.BLOCK
        assert counts == changed[size][1] and identity(trials) == identity(changed[size][0])
        target_count = 3 if size == 6 else 2
        pool = trials[0].pool
        assert len(pool) == len(set(pool)) == sample.BLOCK * target_count
        assert set(pool) == {key for t in trials for _, key, _ in t.target}
        for trial in trials:
            assert len(trial.history) == size - target_count and len(trial.target) == target_count
            assert trial.pool == pool and trial.history[-1][0] // DAY_MS < trial.target[0][0] // DAY_MS
            assert set(pool).isdisjoint(key for _, key, _ in trial.history)
    assert set(catalog) == {key for trials, _ in panels.values() for t in trials for _, key, _ in t.history + t.target}


def test_missing_or_duplicate_works_and_peer_collisions(monkeypatch):
    source = [(f"reader{i}".encode(), _rows(f"reader{i}", _days(3))) for i in range(sample.BLOCK + 3)]
    source[2] = (b"reader2", _rows("reader2", [-10, -9, -8]))
    source[3] = (b"reader3", _rows("reader3", [-10, -9, -8]))
    keys = [row.split(b",")[1].decode() for _, rows in source for row in rows]
    books = {key: {"title": f"Title {key}", "author": f"Author {key}"} for key in keys}
    del books["reader0-work-0"]
    books["reader1-work-1"] = dict(books["reader1-work-0"])
    books["reader3-work-0"] = dict(books["reader2-work-1"])
    _setup(monkeypatch, source, books=books)
    panels, _ = sample.load(Path("/synthetic"), "books", "development")
    counts = panels[3][1]
    assert counts["excluded_insufficient_distinct"] == 2
    assert counts["excluded_cross_reader_collision"] == 1
    assert counts["selected_readers"] == sample.BLOCK


@pytest.mark.parametrize("phase", ["validation", "test"])
def test_fixed_phase_cap_and_hash_order(monkeypatch, phase):
    names = sorted((f"reader{i}" for i in range(4)), key=reader_key)
    source = [(name.encode(), _rows(name, _days(3))) for name in reversed(names)]
    calls = _setup(monkeypatch, source)
    monkeypatch.setattr(sample, "amazon_phase", lambda _: phase)
    monkeypatch.setitem(sample.RAW_CAPS, phase, 2)
    panels, _ = sample.load(Path("/synthetic"), "books", phase)
    assert panels[3][1]["eligible_before_cap"] == 4
    assert panels[3][1]["excluded_raw_cap"] == 2
    assert calls[1][1] == {f"{name}-work-{i}" for name in names[:2] for i in range(3)}


def test_equal_timestamp_targets_use_work_hash_as_tiebreaker(monkeypatch):
    source = [(f"reader{i}".encode(), list(reversed(_rows(f"reader{i}", _days(5)))))
              for i in range(sample.BLOCK)]
    _setup(monkeypatch, source)
    panels, _ = sample.load(Path("/synthetic"), "books", "development")
    for trial in panels[5][0]:
        assert trial.target[0][0] == trial.target[1][0]
        assert [key for _, key, _ in trial.target] == sorted(
            (key for _, key, _ in trial.target), key=reader_key
        )
