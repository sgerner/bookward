"""Public reader-study inputs preserve temporal and identity boundaries."""
from collections import Counter
import gzip
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import reader_model_data as data
from evaluate_reader_ranking import _distinct_works


def _catalog_item(i):
    return {"title": f"Title {i}", "author": f"Author {i}", "genres": [], "description": ""}


def test_contemporary_blocks_share_only_same_quarter_choices_and_omit_incomplete_blocks():
    size = data.LIGHT_BLOCK
    labels = {str(i): _catalog_item(i) for i in range(size * 3 + 10)}
    earlier = [(data.CUTOFF - 10 + i, str(i), 4) for i in range(6)]
    histories = {}
    for i in range(2 * size + 1):
        group = i // size
        stamp = data.CUTOFF + group * 100 * 86_400_000
        histories[str(i)] = [*earlier, (stamp, "2", 1), (stamp + 1, str(10 + i), 4)]
    trials = data._contemporary_blocks(histories, labels, 0)
    assert len(trials) == 2 * size
    assert trials[:size] == data._contemporary_blocks(dict(reversed(histories.items())), labels, size)
    for start in (0, size):
        block = trials[start:start + size]
        inventory = {trial.target[0][1] for trial in block}
        assert len(inventory) == size and len({trial.target[0][0] for trial in block}) == 1
        for trial in block:
            assert trial.history == earlier[-5:]
            assert len(set(trial.pool)) == 40 and set(trial.pool) <= inventory
            assert trial.target[0][1] in trial.pool
    for events in histories.values():
        events[-1] = (data.CUTOFF, "10", 4)
    assert data._contemporary_blocks(histories, labels, 0) == []
    with pytest.raises(ValueError, match="whole blocks"):
        data.light_trials(Path("."), "validation", kindle=False, limit=81)


def test_trial_rows_keeps_isbn_subject_control_and_order():
    catalog = {"a": {**_catalog_item(1), "isbn13": "9780306406157", "genres": ["Science"]},
               "b": {**_catalog_item(2), "isbn13": "9780140328721"}}
    trial = data.Trial([(1234567890000, "a", 4)], [(None, "b", 5)], ["b"])
    rated, candidates = trial.rows(catalog, subjects=False)
    assert rated[0]["isbn13"] == "9780306406157"
    assert candidates[0]["isbn13"] == "9780140328721"
    assert rated[0]["catalog_subjects"] == []
    assert candidates[0]["title"] == catalog["b"]["title"]
    assert rated[0]["rating"] == 4


def test_distinct_works_deduplicates_editions_before_cutoff_split():
    catalog = {"original": {**_catalog_item(1), "isbn13": "9780306406157"},
               "edition": {**_catalog_item(2), "isbn13": "9780306406157"},
               "other": _catalog_item(3)}
    events = [(data.CUTOFF - 1, "original", 5), (data.CUTOFF, "edition", 1),
              (data.CUTOFF + 1, "other", 4)]
    assert [e[1] for e in _distinct_works(events, catalog)] == ["original", "other"]


def test_eligible_review_cutoffs_and_excluded_readers(tmp_path):
    path = tmp_path / "reviews.csv.gz"
    with gzip.open(path, "wt") as out:
        out.write("user_id,parent_asin,rating,timestamp\n")
        for reader in ("keep", "excluded"):
            for i in range(10):
                out.write(f"{reader},old{i},5,{data.START + i}\n")
            for i in range(8):
                out.write(f"{reader},new{i},4,{data.CUTOFF + i}\n")
    inventory, histories = data._eligible_reviews(path, {b"excluded"})
    assert list(histories) == ["keep"]
    assert len(histories["keep"]) == 18
    assert set(inventory) == {f"old{i}" for i in range(10)}
    assert inventory["old0"] == 2  # inventory is independent of reader eligibility
    assert all(event[0] < data.CUTOFF for event in histories["keep"][:10])
    assert all(event[0] >= data.CUTOFF for event in histories["keep"][10:])


def test_partition_split_uses_prior_inventory_and_distinct_history(monkeypatch):
    catalog = {str(i): _catalog_item(i) for i in range(20)}
    histories = {
        reader: [(data.CUTOFF - 10 + i, str(i), 4) for i in range(10)] +
                [(data.CUTOFF + i, str(10 + i), 5) for i in range(8)]
        for reader in ("development-reader", "validation-reader", "test-reader")
    }
    inventory = Counter({str(i): 1 for i in range(18)})
    monkeypatch.setattr(data, "amazon_phase", lambda name: name.split("-")[0])
    calls = []
    def pool(early, targets, cat, population, rng, extra):
        calls.append((early, targets, population, extra))
        return [e[1] for e in targets]
    monkeypatch.setattr(data, "_mixed_pool", pool)
    splits = data._split_reviews(inventory, histories, catalog)
    assert {phase: len(trials) for phase, trials in splits.items()} == {p: 1 for p in data.PHASES}
    for early, targets, population, extra in calls:
        assert len(early) == 10 and all(e[0] < data.CUTOFF for e in early)
        assert len(targets) == 8 and all(e[0] >= data.CUTOFF for e in targets)
        assert all(e[1] in population for e in targets)
        assert extra == 32
    assert all(trial.history == sorted(trial.history) for group in splits.values() for trial in group)
    restricted = data._split_reviews(inventory, histories, catalog, phases=("validation",), limit=1)
    assert set(restricted) == {"validation"} and len(restricted["validation"]) == 1


def test_reserved_goodbooks_test_readers_and_argument_validation(monkeypatch, tmp_path):
    monkeypatch.setattr(data, "goodbooks", lambda directory, phase: ([], {}))
    seen = []
    def audit(*args):
        for i in range(3202):
            seen.append(i)
            yield ([(None, f"h{i}", 5)], [(None, f"t{i}", 4)])
    monkeypatch.setattr(data, "audit_cases", audit)
    monkeypatch.setattr(data, "_mixed_pool", lambda history, target, catalog, population, rng: [target[0][1]])
    trials, _ = data.goodbooks_trials(tmp_path, "test", limit=1)
    assert trials[0].history[0][1] == "h3200"
    with pytest.raises(ValueError):
        data.goodbooks_trials(tmp_path, "test", history=10)
    with pytest.raises(ValueError):
        data.goodbooks_trials(tmp_path, "invalid")
    with pytest.raises(ValueError):
        data.review_trials(tmp_path, kindle=False, phases=("invalid",))


def test_cross_catalog_exclusion_and_kindle_reservation(monkeypatch, tmp_path):
    rows = {
        "Books.csv.gz": [(b"books-long", [b"x"] * 49), (b"books-short", [b"x"] * 48)],
        data.AMAZON_UNFILTERED: [(b"books-zero-long", [b"x"] * 49)],
        data.KINDLE: [(b"kindle-eligible", [b"x"] * 18), (b"kindle-long", [b"x"] * 49)],
    }
    monkeypatch.setattr(data, "_groups", lambda path: iter(rows[str(path.relative_to(tmp_path))]))
    books_excluded = data._exclude(tmp_path, kindle=False)
    assert books_excluded == {b"books-long", b"books-zero-long", b"kindle-eligible", b"kindle-long"}
    kindle_excluded = data._exclude(tmp_path, kindle=True)
    assert kindle_excluded == {b"books-long", b"books-zero-long", b"kindle-long"}
    assert b"books-short" not in kindle_excluded
