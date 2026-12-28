"""Public dual-format sampling has no account or rating-dependent ordering."""

from collections import Counter
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import dual_format_data as data
from goodbooks_data import reader_key


def _item(title, author="Jill Pearson", **kwargs):
    return {"title": title, "author": author, "description": "", "genres": [], **kwargs}


@pytest.mark.parametrize("left,right,panel", [
    (2, 2, "both"), (2, 4, "both"), (4, 4, "both"), (1, 3, "single"), (1, 4, "single"),
    (1, 1, None), (0, 4, None), (2, 1, None), (2, 5, None), (1, 6, None), (3, 9, None),
])
def test_no_previous_or_single_format_samples(left, right, panel):
    assert data._panel(left, right) == data._panel(right, left) == panel


def test_format_cues_removed_without_losing_volume_numbers():
    book = _item(
        "North: Book II (Kindle Edition)", isbn13="9780140449136",
        genres=["Books", "Kindle Store", "Fantasy", "Kindle Short Reads", "eBooks"],
        description="Now in paperback and on Kindle Unlimited.",
    )
    cleaned = data._clean(book)
    assert cleaned["title"] == "North: Book II"
    assert cleaned["genres"] == ["Fantasy"]
    assert not data._FORMAT.search(cleaned["description"])
    assert cleaned["isbn13"] == book["isbn13"]
    assert data._clean(_item("How to Kindle a Fire"))["title"] == "How to Kindle a Fire"


def test_aliases_preserve_series_and_catch_edition_variants():
    seen = data._Index()
    seen.add("0:a", _item("Forest: Rise of the Owl", isbn13="9780140449136"))
    assert seen.has("1:a", _item("Completely Renamed", "Different Author"))
    assert seen.has("1:b", _item("Forest: Rise of the Owl: A Novel", "Jane Pearson Jr."))
    assert seen.has("1:b", _item("Other Edition", "Other Credit", isbn13="9780140449136"))
    assert not seen.has("1:c", _item("Forest: Return of the Fox"))
    assert data._alias(_item("Forest: Book 1")) != data._alias(_item("Forest: Book 2"))
    assert data._alias(_item("[Plain]")) != data._alias(_item("[Different]"))


def _reader(tag, *, swap=False):
    day = data.DAY_MS
    events = [(i * day, f"{int((i < 2) ^ swap)}:{tag}{i}", 1+i) for i in range(4)]
    catalog = {k: _item(f"Volume {tag}{n}", author="Credit " + k) for n, (_, k, _) in enumerate(events)}
    return ("both", reader_key(tag), events), catalog


def test_split_happens_between_days_and_accounts_need_distinct_complete_books():
    (_, _, rows), books = _reader("alpha")
    assert data._split(rows[::-1], books, Counter(), "test") == (rows[:2], rows[2:])
    stamp, key, rating = rows[2]
    invalid = [*rows[:2], (stamp-1, key, rating), rows[3]]
    assert data._split(invalid, books, Counter(), "test") is None
    assert data._split(rows, {}, Counter(), "test") is None
    books[key] = books[rows[0][1]]
    assert data._split(rows, books, Counter(), "test") is None


def test_grouping_ignores_stars_and_keeps_all_anchor_target_pairs_disjoint(monkeypatch):
    monkeypatch.setattr(data, "BLOCK", 2)
    people, catalog = [], {}
    for tag in ("alpha", "beta", "gamma", "delta", "omega"):
        reader, books = _reader(tag, swap=tag == "omega")
        people.append(reader)
        catalog.update(books)
    ordered = sorted(people[:4], key=lambda r: r[1])
    # One reader's future work was already reviewed by another reader.
    catalog[ordered[1][2][-1][1]] = catalog[ordered[0][2][0][1]]
    counts = Counter()
    panels, digest = data.prepare(people, catalog, counts)
    assert len(panels["both"]) == 2 and not panels["single"]
    assert counts["both_2_0_collision"] == 1
    assert counts["both_2_2_incomplete"] == 1
    assert len(panels["both"][0].pool) == 4
    changed = [(name, d, [(t, k, 6-r) for t, k, r in events]) for name, d, events in reversed(people)]
    other, changed_digest = data.prepare(changed, catalog, Counter())
    assert changed_digest != digest
    assert [t.pool for t in panels["both"]] == [t.pool for t in other["both"]]


def test_source_partition_and_no_isbn_in_scorer_inputs(monkeypatch, tmp_path):
    monkeypatch.setattr(data, "BLOCK", 1)
    uid = next(str(i) for i in range(100) if data.amazon_phase(str(i)) == "development")
    facts = [f"{uid},work{i},4,{i * data.DAY_MS}".encode() for i in range(4)]

    def groups(path):
        if path == tmp_path / data.KINDLE:
            yield uid.encode(), facts[:2]
        elif path == tmp_path / data.AMAZON_UNFILTERED:
            yield uid.encode(), facts[2:]

    monkeypatch.setattr(data, "_groups", groups)
    monkeypatch.setattr(data, "_review_metadata", lambda _dir, kindle: kindle)
    monkeypatch.setattr(data, "_catalog", lambda _path, wanted: {
        k: _item(k, isbn13="9780140449136" if k == "work1" else None) for k in wanted
    })
    panels, books, _, _ = data.sample(tmp_path, "development")
    assert len(panels["both"]) == 1 and len(books) == 4
    assert all("isbn13" not in b for b in books.values())
    assert not data.sample(tmp_path, "validation")[0]["both"]
    with pytest.raises(ValueError):
        data.sample(tmp_path, "all")
