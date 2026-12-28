"""Synthetic account, clock, edition and partition checks for longer histories."""
from collections import Counter
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import mature_reader_data as sample
from length_study_data import prepare


@pytest.mark.parametrize(("bucket", "phase"), [
    (0, "development"), (50, "development"), (51, None), (101, None),
    (102, "validation"), (152, "validation"), (153, "test"), (255, "test"),
])
def test_prior_validation_is_never_reused(monkeypatch, bucket, phase):
    monkeypatch.setattr(sample, "reader_key", lambda _: bytes([bucket]))
    assert sample.partition("a") == phase


def _reviews(owner, size, recent=0):
    start = sample.BOOKS_CUTOFF - (size - recent) * sample.DAY_MS
    return [f"{owner},{owner}-{i},3.0,{start + i * sample.DAY_MS}".encode() for i in range(size)]


def test_reserve_filtered_readers_and_use_complete_history(monkeypatch):
    filtered, raw, other = (Path(p) for p in ("filtered", "raw", "other"))
    rows = {
        filtered: {"old": (49, 22), "recent": (49, 24), "late": (49, 23), "unused": (49, 21),
                   "large": (274, 0), "uncatalogued": (48, 22)},
        raw: {"old": (53, 22), "recent": (53, 24), "late": (53, 24), "unused": (54, 23),
              "large": (274, 0), "uncatalogued": (56, 24), "small": (48, 30), "newer": (273, 25),
              "none": (49, 23), "too-large": (274, 27)},
        other: {"old": (5, 0), "uncatalogued": (2, 0)},
    }

    def groups(path):
        for key, (count, recent) in rows[path].items():
            yield key.encode(), _reviews(key, count, recent)

    monkeypatch.setattr(sample, "_groups", groups)
    monkeypatch.setattr(sample, "partition", lambda k: None if k == "unused" else "validation")
    excluded, selected = sample._long_eligibility([raw, other], filtered, "validation")
    assert excluded == {b"old", b"recent", b"late", b"unused", b"large"}
    assert [(name, owner, len(events), len(cross)) for name, owner, events, cross in selected] == [
        ("earlier", sample.reader_key("old"), 53, 5),
        ("incomplete", sample.reader_key("uncatalogued"), 56, 2),
        ("incomplete", sample.reader_key("newer"), 273, 0),
    ]


def _works(owner, size):
    keys = [f"{owner}-{i}" for i in range(size)]
    return ([(i * sample.DAY_MS, k, 1 + i % 5) for i, k in enumerate(keys)],
            {k: {"title": f"Title {k}", "author": f"Author {k}"} for k in keys})


def test_check_count_before_merging_identical_works_and_remove_whole_cutoff_day():
    rows, catalog = _works("text", 49)
    catalog["text-1"] = catalog["text-0"]
    counts = Counter()
    assert sample._eligible_long(rows, catalog, "incomplete", counts) == []
    assert counts["possible_filtered_overlap"] == 1
    catalog.pop("text-2")
    rows[-13] = (rows[-12][0], rows[-13][1], rows[-13][2])
    eligible = sample._eligible_long(rows, catalog, "incomplete", counts)
    assert len(eligible) == 46 and counts["embargoed"] == 1
    assert eligible[-13][0] // sample.DAY_MS < eligible[-12][0] // sample.DAY_MS
    assert eligible[-12:] == rows[-12:]
    assert sample._eligible_long(rows[-37:], catalog, "earlier", counts) == []
    assert counts["too_few_before_cutoff_day"] == 1


def test_shorter_transfer_panels_require_at_least_25_distinct_prior_ratings():
    catalog = {}
    records = []
    for i in range(11):
        history, books = _works(f"r{i}", 32 if not i else 33)
        catalog.update(books)
        records.append((bytes([i]), history, []))
    # The first otherwise eligible reader already has the target on another device.
    records[1][2].append((0, "alternate"))
    records[2][2].append((0, "no-metadata"))
    size, targets = sample.shape("kindle-blocked")
    trials, counts = prepare(
        records, catalog, {"alternate": catalog["r1-32"]},
        minimum_history=sample.MINIMUM, block_size=size, targets=targets,
    )
    assert counts["too_few_works"] == counts["known_in_other_format"] == 1
    assert counts["unresolved_other_history"] == counts["blocks"] == 1
    assert len(trials) == 8 and all(len(t.history) == 25 and len(t.pool) == 64 for t in trials)


def test_duplicate_participant_across_long_and_transfer_panels_is_rejected(tmp_path, monkeypatch):
    key = sample.reader_key("participant")
    monkeypatch.setattr(sample, "_review_metadata", lambda *_: None)
    monkeypatch.setattr(sample, "_long_eligibility", lambda *_: (set(), [("earlier", key, [], [])]))
    monkeypatch.setattr(sample, "_select", lambda *_, **__: iter([("books", key, [], [])]))
    with pytest.raises(ValueError, match="Repeated account"):
        sample.load(tmp_path, "development")
