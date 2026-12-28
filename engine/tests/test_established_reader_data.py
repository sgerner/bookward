"""Synthetic cohorts only. Sampling must never depend on stars."""
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import established_reader_data as data


def _records(key, count, recent):
    return [
        f"{key},{key}-{i},4,{data.BOOKS_CUTOFF + (i + recent - count) * data.DAY_MS}".encode()
        for i in range(count)
    ]


def _examples(size, *, count=49):
    histories, catalog = [], {}
    for reader in range(size):
        events = []
        for i in range(count):
            key = f"account-{reader}-book-{i}"
            catalog[key] = {"title": f"Title {key}", "author": f"Author {key}"}
            events.append((data.BOOKS_CUTOFF + (i - 26) * data.DAY_MS + reader, key, 1 + i % 5))
        histories.append((data.reader_key(f"user-{reader}"), events))
    return histories, catalog


@pytest.mark.parametrize("size, recent, eligible", [
    (48, 23, None), (49, 23, "earlier"), (49, 24, "incomplete"),
    (273, 0, "earlier"), (274, 0, None), (274, 50, None),
])
def test_raw_eligibility(size, recent, eligible):
    records = _records("reader", size, recent)[::-1]
    for panel in data.PANELS:
        events = data.eligible(records, panel)
        assert (events is not None) == (eligible == panel)
        if events:
            assert events == sorted(events)


def test_reserves_across_both_releases_and_respects_partitions(monkeypatch, tmp_path):
    def groups(path):
        if path == tmp_path / "Books.csv.gz":
            yield b"earlier", _records("earlier", 49, 23)
            yield b"reserved", _records("reserved", 49, 24)
            yield b"second", _records("second", 48, 23)
            yield b"test", _records("test", 49, 23)
        else:
            for key in ("earlier", "reserved", "second", "test"):
                yield key.encode(), _records(key, 70, 25)

    monkeypatch.setattr(data, "_groups", groups)
    monkeypatch.setattr(data, "amazon_phase", lambda k: "test" if k == "test" else "validation")
    sampled = data.histories(tmp_path, "validation")
    assert [k for k, _ in sampled["earlier"]] == [data.reader_key("earlier")]
    assert [k for k, _ in sampled["incomplete"]] == [data.reader_key("second")]
    with pytest.raises(ValueError):
        data.histories(tmp_path, "any")


def test_possible_overlap_is_excluded_before_deduplication():
    raw, catalog = _examples(3)
    catalog[raw[0][1][1][1]] = catalog[raw[0][1][0][1]]
    for _, events in raw[1:]:
        del catalog[events[0][1]]
    cases, counts = data.prepare_panel(raw, catalog, "incomplete", block_size=2)
    assert len(cases) == 2
    assert counts["excluded_possible_overlap"] == 1
    assert all(len(t.history) == 36 for t in cases)


def test_embargoes_entire_target_day_and_ignores_ratings():
    raw, catalog = _examples(3, count=38)
    for _, events in raw:
        start, key, rating = events[-13]
        events[-13] = (start + data.DAY_MS, key, rating)
    raw[-1][1].pop(0)
    cases, counts = data.prepare_panel(raw, catalog, "earlier", block_size=2)
    assert counts["embargoed_works"] == 2
    assert counts["excluded_few_prior_days"] == 1
    assert len(cases) == 2
    assert len(cases[0].pool) == 24
    for t in cases:
        assert len(t.history) == 25
        assert max(x[0] for x in t.history) // data.DAY_MS < t.target[0][0] // data.DAY_MS
    altered = [(k, [(s, code, 6 - r) for s, code, r in events]) for k, events in raw[::-1]]
    again, report = data.prepare_panel(altered, catalog, "earlier", block_size=2)
    assert report == counts
    assert [t.pool for t in again] == [t.pool for t in cases]
    assert [row[:2] for t in cases for row in t.history] == [row[:2] for t in again for row in t.history]


def test_prevents_pooled_targets_from_matching_a_peer_history():
    raw, catalog = _examples(3)
    # A different edition of a book that another reader already rated.
    for reader, idx in ((0, 3), (1, -3)):
        catalog[raw[reader][1][idx][1]]["isbn13"] = "9780140328721"
    cases, counts = data.prepare_panel(raw, catalog, "earlier", block_size=2)
    assert len(cases) == 2
    assert counts["excluded_cross_reader_collision"] == 1
