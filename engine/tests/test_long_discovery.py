"""Synthetic checks for long-history Kindle trial selection and scoring."""
from copy import deepcopy
from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import evaluate_long_discovery as study


def _item(key):
    return {"title": f"Title {key}", "author": f"Author {key}", "genres": [], "description": ""}


def _rows(prior, later, after_2022=0):
    return [f"r,old{i},4,{study.CUTOFF - 1000 + i}\n".encode() for i in range(prior)] + [
        f"r,new{i},5,{study.CUTOFF + i}\n".encode() for i in range(later)
    ] + [f"r,last{i},4,{study.V5_CUTOFF + i}\n".encode() for i in range(after_2022)]


def test_raw_eligibility_excludes_v5_kindle_and_short_readers():
    assert study.eligible_events(_rows(100, 8)) is not None
    assert study.eligible_events(_rows(99, 8)) is None
    assert study.eligible_events(_rows(100, 7)) is None
    assert study.eligible_events(_rows(100, 8, 23)) is not None
    assert study.eligible_events(_rows(100, 8, 24)) is None


def test_release_excludes_both_long_books_sources_and_phase(monkeypatch, tmp_path):
    groups = {
        "Books.csv.gz": [(b"filtered", [b"x"] * 49)],
        study.AMAZON_UNFILTERED: [(b"unfiltered", [b"x"] * 49)],
        study.KINDLE: [(b"filtered", _rows(100, 8)), (b"unfiltered", _rows(100, 8)),
                       (b"keep", _rows(100, 8)), (b"oldtest", _rows(100, 8, 24)),
                       (b"otherphase", _rows(100, 8))],
    }
    monkeypatch.setattr(study, "_review_metadata", lambda *_: tmp_path / "metadata")
    monkeypatch.setattr(study, "_groups", lambda path: iter(groups[str(path.relative_to(tmp_path))]))
    monkeypatch.setattr(study, "amazon_phase", lambda i: "test" if i == "otherphase" else "validation")
    monkeypatch.setattr(study, "_catalog", lambda path, wanted: {k: _item(k) for k in wanted})
    histories, catalog = study.load_public(tmp_path, "validation")
    assert set(histories) == {"keep"}
    assert {e[1] for e in histories["keep"]} <= set(catalog)


def _histories():
    histories = {}
    for size in (100, 250):
        # The 17th small reader establishes that incomplete blocks are skipped.
        for reader in range(17 if size == 100 else 16):
            key = f"{size}-{reader:02d}"
            prior = [(study.CUTOFF - 1000 + i, f"h{size}-{i}", 4) for i in range(size)]
            # Earlier quarter readers sort before later quarter readers,
            # independently of their identifier hash.
            when = study.CUTOFF + (reader % 2) * 100 * 86400000
            targets = [(when + i, f"t{key}-{i}", 5 if i % 2 else 1) for i in range(8)]
            histories[key] = prior + targets
    catalog = {key: _item(key) for events in histories.values() for _, key, _ in events}
    return histories, catalog


def test_blocks_share_fixed_pools_separate_history_strata_and_sort_by_quarter(monkeypatch):
    histories, catalog = _histories()
    monkeypatch.setattr(study, "amazon_phase", lambda _: "validation")
    first = study.prepare(histories, catalog, "validation")
    assert first == study.prepare(dict(reversed(list(histories.items()))), catalog, "validation")
    assert first["counts"]["eligible_100"] == 17 and first["counts"]["incomplete_100"] == 1
    assert first["counts"]["eligible_250"] == 16
    assert len(first["groups"]["100"]) == len(first["groups"]["250"]) == 16
    study.validate(first)
    for size, group in first["groups"].items():
        target_population = {e[1] for sample in group for e in sample["target"]}
        dates = [min(e[0] for e in sample["target"]) for sample in group]
        assert dates == sorted(dates)
        for sample in group:
            assert len(sample["history"]) >= int(size)
            assert len(sample["pool"]) == 40 and set(sample["pool"]) <= target_population
            assert set(sample["pool"]).isdisjoint(e[1] for e in sample["history"])
            assert [e[1] for e in sample["target"]] == sorted(
                (e[1] for e in sample["target"]), key=study.reader_key,
            )
    damaged = deepcopy(first)
    damaged["groups"]["100"][0]["pool"][0] = damaged["groups"]["100"][0]["history"][0][1]
    with pytest.raises(ValueError, match="frozen trial"):
        study.validate(damaged)


def test_scoring_uses_full_author_history_with_shared_pool_and_filter_before_slate(monkeypatch):
    catalog = {str(i): _item(i) for i in range(140)}
    catalog["100"]["author"] = catalog["0"]["author"]
    history = [(study.CUTOFF - 1000 + i, str(i), 4) for i in range(100)]
    target = [(study.CUTOFF + i, str(100 + i), 5) for i in range(8)]
    sample = {"history": history, "target": target, "pool": [str(i) for i in range(100, 140)]}
    reads = {str(i): np.array([1.0, 0.0]) for i in range(100)}
    queries = {str(i): np.array([0.0, 1.0]) for i in range(100, 140)}
    calls, slates = [], []
    monkeypatch.setattr(study, "prepare_read_profile", lambda rows, vectors, **kwargs: len(rows))
    def rank(profile, candidates, vectors, **options):
        calls.append((profile, candidates, vectors, options))
        return [{**row, "score": 100 - row["id"]} for row in candidates]
    monkeypatch.setattr(study, "rank_candidates_with_profile", rank)
    def slate(items, vectors):
        slates.append([row["id"] for row in items])
        return items, {}
    monkeypatch.setattr(study, "diversify_discovery_slate", slate)
    results = study.score_one(sample, "100", catalog, reads, queries, object(), object(), object())
    assert [call[0] for call in calls] == [100, 25, 100]
    assert calls[0][1] is calls[1][1] is calls[2][1]
    assert calls[0][2] is calls[1][2] is calls[2][2]
    assert all(call[3]["publication_era"] is False for call in calls)
    assert all(1 in slates[i] and 1 not in slates[i + 1] for i in (0, 2, 4))
    for result in results.values():
        assert result["hits"] == 8 and result["new_author_hits"] == 7
        assert result["filtered_high"] == 7 and result["filtered_slots"] == 8
