"""Synthetic invariants for matched quarterly reader pools."""
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import recent_reader_data as study
from afterword_engine.identity import BookRowIdentityMatcher


def _item(key, **extra):
    return {"title": f"Title {key}", "author": f"Author {key}", "genres": [], "description": "", **extra}


def _time(year, month, day=1):
    return int(datetime(year, month, day, tzinfo=UTC).timestamp() * 1000)


def _records(reader, events):
    return [f"{reader},{key},{rating},{stamp}\n".encode() for stamp, key, rating in events]


def test_quarters_stop_at_last_full_and_record_allowed_partial():
    full, counts = study._quarters(_time(2023, 7))
    assert full[-1] == (_time(2023, 7), _time(2023, 10))
    assert counts == {"last_full_quarter": 20232, "partial_2023_q3": 1}
    full, counts = study._quarters(_time(2023, 4, 15))
    assert full[-1] == (_time(2023, 1), _time(2023, 4))
    assert counts == {"last_full_quarter": 20231, "partial_2023_q3": 0}
    assert study._quarters(_time(2020, 12))[0] == []


def test_cross_catalog_exclusion_and_global_first_observation(monkeypatch, tmp_path):
    first = _time(2020, 1, 2)
    after = _time(2020, 1, 5)
    def six(name, start=first):
        return _records(name, [(start + i, f"{name}-{i}", 4) for i in range(6)])
    groups = {
        "Books.csv.gz": [(b"long-filtered", [b"x"] * 49), (b"mixed-filtered", [b"x"] * 18)],
        study.AMAZON_UNFILTERED: [(b"long-books", [b"x"] * 49), (b"mixed-books", [b"x"] * 18)],
        study.KINDLE: [
            (b"long-filtered", six("long-filtered")),
            (b"mixed-filtered", six("mixed-filtered")),
            (b"long-books", six("long-books")),
            (b"mixed-books", six("mixed-books")),
            (b"keep", six("keep", after)),
            (b"old", six("old", _time(2019, 12, 31))),
            (b"mixed-long-kindle", _records("mixed-long-kindle", [(first + i, f"ml-{i}", 5) for i in range(18)])),
            (b"earliest", _records("earliest", [(first, "keep-0", 1)])),
        ],
    }
    groups[study.AMAZON_UNFILTERED].append((b"mixed-long-kindle", [b"x"] * 18))
    monkeypatch.setattr(study, "_groups", lambda path: iter(groups[str(path.relative_to(tmp_path))]))
    monkeypatch.setattr(study, "amazon_phase", lambda _: "validation")
    excluded, mixed = study._cross_exclusions(tmp_path, kindle=True)
    histories, first_seen, latest, counts = study._scan_category(
        tmp_path / study.KINDLE, "validation", excluded, mixed, kindle=True,
    )
    assert set(histories) == {"keep", "mixed-long-kindle"}
    assert first_seen["keep-0"] == first  # from an ineligible reader
    assert counts["cross_study_excluded"] == 2 and counts["pre_2020_excluded"] == 1
    assert latest == after + 5
    excluded, _ = study._cross_exclusions(tmp_path, kindle=False)
    assert {b"long-filtered", b"keep", b"mixed-long-kindle"} <= excluded


def test_earliest_boundary_first_eligible_target_and_strict_publication_cutoff():
    start = _time(2021, 1)
    prior = [(start - study.DAY_MS * (30 - i), f"h{i}", 5) for i in range(5)]
    too_new = (start + 10, "same-boundary", 1)
    target = (start + 20, "valid", 4)
    later = (start + 30, "later", 5)
    catalog = {key: _item(key) for _, key, _ in [*prior, too_new, target, later]}
    first = {"same-boundary": start, "valid": start - study.LOOKBACK_MS,
             "later": start - study.DAY_MS}
    cases, counts = study._eligible_cases({"reader": [*prior, too_new, target, later]}, catalog, first,
                                           [(start, _time(2021, 4)), (_time(2021, 4), _time(2021, 7))])
    assert counts["qualifying_readers"] == 1
    _, _, history, selected, earlier = cases[0]
    assert selected == target and history == prior
    assert too_new in earlier and later not in earlier
    first["valid"] -= 1
    cases, _ = study._eligible_cases({"reader": [*prior, too_new, target, later]}, catalog, first,
                                     [(start, _time(2021, 4))])
    assert cases[0][3] == later


def test_greedy_blocks_reject_pool_and_full_history_conflicts():
    quarter = _time(2021, 1)
    ids = sorted((f"reader-{i}" for i in range(43)), key=study.reader_key)
    catalog = {}
    cases = []
    for i, identifier in enumerate(ids):
        target_key = f"t{i}"
        catalog[target_key] = _item(target_key)
        history = [(quarter - 10 + j, f"h{i}-{j}", 4) for j in range(5)]
        for _, key, _ in history:
            catalog[key] = _item(key)
        cases.append((quarter, identifier, history, (quarter + 100, target_key, 5), list(history)))
    # Reader 1's candidate shares an ISBN with reader 0's target.
    catalog["t0"]["isbn13"] = catalog["t1"]["isbn13"] = "9780306406157"
    # Reader 2 has a read by the first candidate's author/title outside its
    # five supplied history items, as can happen earlier in the same quarter.
    catalog["extra"] = dict(catalog["t0"])
    cases[2][4].append((quarter + 1, "extra", 1))
    # Reader 3's target was previously read by reader 0.
    catalog["earlier3"] = dict(catalog["t3"])
    cases[0][4].append((quarter - 1, "earlier3", 5))
    blocks, counts = study._blocks(list(reversed(cases)), catalog)
    assert counts["conflicting_readers"] == 3 and counts["incomplete_readers"] == 0
    assert len(blocks) == 1 and len(blocks[0]) == 40
    assert all(trial.pool == blocks[0][0].pool for trial in blocks[0])
    assert {trial.target[0][1] for trial in blocks[0]} == set(blocks[0][0].pool)
    assert len(BookRowIdentityMatcher(catalog[k] for k in blocks[0][0].pool)._items) == 40
    assert study._blocks(cases, catalog) == (blocks, counts)


def test_recent_trials_shared_quarter_pools_limit_and_rating_independence(monkeypatch, tmp_path):
    quarter = _time(2021, 1)
    histories = {}
    for i in range(80):
        history = [(quarter - (30 - j) * study.DAY_MS, f"h{i}-{j}", 4) for j in range(5)]
        histories[f"reader-{i}"] = [*history, (quarter + i, f"t{i}", 1 if i % 2 else 5)]
    catalog = {key: _item(key) for events in histories.values() for _, key, _ in events}
    first = {key: quarter - study.DAY_MS for key in catalog}
    calls = []
    monkeypatch.setattr(study, "_review_metadata", lambda path, kindle: calls.append((path, kindle)) or path / "meta")
    monkeypatch.setattr(study, "_cross_exclusions", lambda path, kindle: (set(), set()))
    monkeypatch.setattr(study, "_scan_category", lambda *a, **kw: (histories, first, _time(2021, 4), Counter()))
    monkeypatch.setattr(study, "_catalog", lambda path, wanted: {k: catalog[k] for k in wanted})
    all_trials, all_catalog, counts = study.recent_trials(tmp_path, "validation", kindle=True)
    limited, selected_catalog, limit_counts = study.recent_trials(tmp_path, "validation", kindle=True, limit=40)
    assert calls == [(tmp_path, True), (tmp_path, True)]
    assert counts["complete_blocks"] == 2 and counts["selected_readers"] == 80
    assert limited == all_trials[:40] and limit_counts["selected_blocks"] == 1
    assert len(all_catalog) == 80 * 6 and len(selected_catalog) == 40 * 6
    assert all(t.pool == all_trials[0].pool for t in all_trials[:40])
    changed = {name: [*events[:-1], (*events[-1][:2], 6 - events[-1][2])]
               for name, events in histories.items()}
    monkeypatch.setattr(study, "_scan_category", lambda *a, **kw: (changed, first, _time(2021, 4), Counter()))
    other, _, _ = study.recent_trials(tmp_path, "validation", kindle=True)
    assert [t.pool for t in all_trials] == [t.pool for t in other]
    assert [[e[1] for e in t.target] for t in all_trials] == [[e[1] for e in t.target] for t in other]
    with pytest.raises(ValueError, match="blocks of 40"):
        study.recent_trials(Path("."), "validation", kindle=True, limit=41)
