"""Synthetic page-length study guards. No real reader or catalog data."""
import csv
import gzip
from hashlib import sha256
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from evaluate_reader_ranking import DAY_MS
from goodbooks_data import reader_key
import length_crossing as crossing
import length_study_data as sample
from reader_model_data import CUTOFF, _catalog, _listed_pages


def _records(name, size, earlier, rating="3"):
    return [f"{name},{name}-story-{i},{rating},{CUTOFF + (i - earlier) * DAY_MS}".encode()
            for i in range(size)]


def _reader(name, size=18, start=0):
    events, books = [], {}
    for i in range(size):
        key = f"{name}-story-{i}"
        events.append((CUTOFF + (start + i) * DAY_MS, key, 1 + i % 5))
        books[key] = {"title": f"Story {key}", "author": f"Author {key}", "page_count": 100 + i}
    return events, books


@pytest.mark.parametrize("kindle,total,other,earlier,listed,expected", [
    (False, 17, 6, 0, 0, None), (False, 18, 6, 0, 0, "books"),
    (False, 48, 17, 0, 0, "books"), (False, 49, 6, 0, 0, None),
    (False, 28, 4, 0, 0, None), (False, 29, 4, 0, 0, None),
    (False, 18, 18, 10, 0, None), (False, 18, 5, 10, 7, "books-blocked"),
    (False, 18, 5, 10, 8, None), (True, 18, 5, 10, 7, "kindle-blocked"),
    (True, 18, 49, 10, 7, None), (True, 18, 5, 9, 0, None),
])
def test_panel_boundaries(kindle, total, other, earlier, listed, expected):
    assert sample.panel(kindle=kindle, total=total, other=other, earlier=earlier, later_listed=listed) == expected


def test_select_partition_and_raw_inventory_guards(monkeypatch):
    root = Path("/synthetic")
    source, other = sample.AMAZON_UNFILTERED, sample.KINDLE
    groups = {
        source: [(name.encode(), _records(name, 18, 10, rating)) for name, rating in [
            ("accepted", "4"), ("listed", "4"), ("excluded", "invalid"), ("wrong", "invalid")]]
        + [(b"inventory", [f"inventory,listed-story-{i},1,{CUTOFF - DAY_MS}".encode() for i in range(10, 18)])],
        other: [(name.encode(), _records(name, 5, 0, "invalid"))
                for name in ("accepted", "listed", "excluded", "wrong")],
    }
    monkeypatch.setattr(sample, "_groups", lambda path: iter(groups[str(path.relative_to(root))]))
    monkeypatch.setattr(sample, "amazon_phase", lambda key: "test" if key == "wrong" else "development")
    found = list(sample._select(root / source, root / other, {b"excluded"}, "development"))
    assert len(found) == 1
    panel, identifier, history, prior = found[0]
    assert (panel, identifier) == ("books-blocked", reader_key("accepted"))
    assert len(history) == 18 and len(prior) == 5
    assert all(len(event) == 2 for event in prior)


def test_prepare_distinct_works_and_whole_day_boundary():
    events, catalog = _reader("fewer")
    catalog[events[1][1]] = dict(catalog[events[0][1]])
    same, other = _reader("same")
    same[10] = (same[9][0], *same[10][1:])
    _, counts = sample.prepare([(b"a", events, []), (b"b", same, [])], catalog | other, {})
    assert counts["too_few_works"] == counts["same_day"] == 1
    assert counts["readers"] == 0


def test_other_format_prior_history_and_peer_collisions():
    records, catalog = [], {}
    for i in range(5):
        events, books = _reader(str(i), start=i)
        records.append((str(i).encode(), events, []))
        catalog.update(books)
    other = {"edition": dict(catalog[records[0][1][10][1]])}
    records[0] = (records[0][0], records[0][1], [(records[0][1][10][0], "edition")])
    records[1] = (records[1][0], records[1][1], [(records[1][1][10][0], "missing")])
    records[2] = (records[2][0], records[2][1], [(records[2][1][10][0] + DAY_MS, "missing")])
    other["peer-edition"] = dict(catalog[records[2][1][10][1]])
    records[3] = (records[3][0], records[3][1], [(records[3][1][10][0], "peer-edition")])
    other["later-edition"] = dict(catalog[records[4][1][10][1]])
    records[2] = (records[2][0], records[2][1], records[2][2] + [(records[2][1][10][0], "later-edition")])
    _, counts = sample.prepare(records, catalog, other)
    assert counts["known_in_other_format"] == 1
    assert counts["unresolved_other_history"] == counts["other_works_without_metadata"] == 1
    assert counts["collision_with_peer"] == 2
    assert counts["incomplete"] == 1


def test_block_membership_ignores_ratings_and_page_counts():
    records, catalog = [], {}
    for i in range(sample.BLOCK + 1):
        events, books = _reader(str(i), start=i)
        records.append((str(i).encode(), events, []))
        catalog.update(books)
    trials, counts = sample.prepare(records, catalog, {})
    altered = [(identifier, [(time, key, 6 - rating) for time, key, rating in events], cross)
               for identifier, events, cross in reversed(records)]
    changed_catalog = {key: {**book, "page_count": 10000 - book["page_count"]} for key, book in catalog.items()}
    changed, changed_counts = sample.prepare(altered, changed_catalog, {})
    assert counts == changed_counts
    assert len(trials) == sample.BLOCK and counts["incomplete"] == 1
    def identities(rows):
        return [(t.pool, [e[1] for e in t.history], [e[1] for e in t.target]) for t in rows]
    assert identities(trials) == identities(changed)
    pool = trials[0].pool
    assert len(pool) == len(set(pool)) == sample.BLOCK * sample.TARGETS
    assert set(pool) == {key for t in trials for _, key, _ in t.target}
    assert all(t.pool == pool and t.history[-1][0] // DAY_MS < t.target[0][0] // DAY_MS for t in trials)
    assert all(not set(pool).intersection(key for _, key, _ in t.history) for t in trials)


def test_load_partition_and_metadata_scope(tmp_path, monkeypatch):
    with pytest.raises(ValueError, match="partition"):
        sample.load(tmp_path, "invalid")
    records, books, other = [], {}, {}
    for i in range(sample.BLOCK):
        events, catalog = _reader(str(i), start=i)
        records.append(("books-blocked", str(i).encode(), events, [(events[0][0], f"other-{i}")]))
        books.update(catalog)
        other[f"other-{i}"] = {"title": f"Cross {i}", "author": f"Writer {i}", "page_count": 200}
    monkeypatch.setattr(sample, "_groups", lambda _: iter([]))
    monkeypatch.setattr(sample, "_review_metadata", lambda _, kindle: "kindle" if kindle else "books")
    monkeypatch.setattr(sample, "_select", lambda path, *_: iter(records if path.name == Path(sample.AMAZON_UNFILTERED).name else []))
    calls = []
    def catalog(path, wanted, *, with_page_counts):
        calls.append((path, wanted, with_page_counts))
        return {k: (books if path == "books" else other)[k] for k in wanted}
    monkeypatch.setattr(sample, "_catalog", catalog)
    trials, returned, counts = sample.load(tmp_path, "development")["books-blocked"]
    assert len(trials) == counts["readers"] == sample.BLOCK
    assert all(call[2] for call in calls) and calls[1][1] == set(other)
    assert set(returned) == {key for t in trials for _, key, _ in t.history + t.target}
    assert set(returned).isdisjoint(other)


@pytest.mark.parametrize("details,expected", [
    ({"Print length": " 320 pages ", "Hardcover": "320 pages"}, 320),
    ({"Paperback": "1 page"}, 1), ({"Paperback": "10000 pages"}, 10000),
    ({"Paperback": "10001 pages"}, None), ({"Paperback": "0 pages"}, None),
    ({"Paperback": "320 pages", "Hardcover": "321 pages"}, None),
    ({"Paperback": 320, "Other": "320 pages"}, None), ({"Paperback": "about 320 pages"}, None),
])
def test_listed_pages_requires_unambiguous_exact_fields(details, expected):
    assert _listed_pages(details) == expected


def test_catalog_page_counts_are_opt_in(tmp_path):
    path = tmp_path / "metadata.jsonl.gz"
    items = [{"parent_asin": key, "title": "A story", "author": {"name": "A writer"},
              "details": {"Paperback": "123 pages"}} for key in ("wanted", "unwanted")]
    with gzip.open(path, "wt", encoding="utf-8") as output:
        for item in items:
            output.write(json.dumps(item) + "\n")
    default = _catalog(path, {"wanted"})
    opted_in = _catalog(path, {"wanted"}, with_page_counts=True)
    assert set(default) == set(opted_in) == {"wanted"}
    assert "page_count" not in default["wanted"]
    assert opted_in["wanted"] == {**default["wanted"], "page_count": 123}


def test_edition_lengths_require_consistent_work_count_and_title(tmp_path, monkeypatch):
    crossing_dir, library = tmp_path / "crossing", tmp_path / "library"
    crossing_dir.mkdir()
    library.mkdir()
    (library / "editions.txt.gz").write_bytes(b"synthetic edition release")
    monkeypatch.setattr(crossing, "_verify_release", lambda *_: None)
    monkeypatch.setitem(crossing.SHA256, "editions", sha256(b"synthetic edition release").hexdigest())
    rows = [("9780306406157", "A Unique Tale"), ("9780140328721", "Another Tale"),
            ("9780590353427", "Title In Catalog")]
    with (crossing_dir / "Books.csv").open("w", encoding="utf-8", newline="") as output:
        writer = csv.writer(output)
        writer.writerow(["ISBN", "Book-Title"])
        writer.writerows(rows)
    def edition(isbn, title, pages):
        return {"isbn_13": [isbn], "title": title, "number_of_pages": pages, "works": [{"key": "/works/OL1W"}]}
    items = [edition(rows[0][0], rows[0][1], 120), edition(rows[0][0], rows[0][1], 120),
             edition(rows[1][0], rows[1][1], 200), edition(rows[1][0], rows[1][1], 201),
             edition(rows[2][0], "Different Title", 300)]
    monkeypatch.setattr(crossing, "_rows", lambda *_: iter([(json.dumps(item).encode(),) for item in items]))
    assert crossing.edition_lengths(crossing_dir, library) == {rows[0][0]: 120}


@pytest.mark.parametrize("change", [
    {"number_of_pages": True}, {"number_of_pages": 11}, {"number_of_pages": 2049},
    {"isbn_13": ["9780306406157", "9780140328721"]},
    {"works": []}, {"works": [{"key": "/works/OL1W"}, {"key": "/works/OL2W"}]},
])
def test_edition_candidate_rejects_ambiguous_or_invalid_evidence(change):
    item = {"isbn_13": ["9780306406157"], "number_of_pages": 120,
            "works": [{"key": "/works/OL1W"}], "title": "A Tale"}
    item.update(change)
    assert crossing._candidate(item, {"9780306406157"}) is None


def test_load_rejects_reader_present_in_both_formats(tmp_path, monkeypatch):
    events, _ = _reader("duplicate")
    monkeypatch.setattr(sample, "_groups", lambda _: iter([]))
    monkeypatch.setattr(sample, "_review_metadata", lambda *_: None)
    monkeypatch.setattr(sample, "_select", lambda *_: iter([("books-blocked", b"same", events, [])]))
    with pytest.raises(ValueError, match="more than once"):
        sample.load(tmp_path, "development")


def test_kindle_selection_enforces_cross_format_limits(monkeypatch):
    root = Path("/synthetic")
    source, other = sample.KINDLE, sample.AMAZON_UNFILTERED
    groups = {
        source: [(name.encode(), _records(name, 18, early)) for name, early in
                 (("accepted", 10), ("too-few-early", 9), ("too-many-cross", 10))],
        other: [(b"accepted", _records("accepted", 5, 0, "invalid")),
                (b"too-few-early", _records("too-few-early", 5, 0, "invalid")),
                (b"too-many-cross", _records("too-many-cross", 49, 0, "invalid"))],
    }
    monkeypatch.setattr(sample, "_groups", lambda path: iter(groups[str(path.relative_to(root))]))
    monkeypatch.setattr(sample, "amazon_phase", lambda _: "development")
    found = list(sample._select(root / source, root / other, set(), "development"))
    assert [(panel, identifier) for panel, identifier, _, _ in found] == [
        ("kindle-blocked", reader_key("accepted"))
    ]
