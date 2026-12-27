"""Counterfactual and partition checks for the joint topic experiment."""

from pathlib import Path
import sys

import numpy as np
import pytest

from afterword_engine.rating_preferences import RatingPreferences

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import evaluate_topic_transfer as study


def _events(*counts):
    dates = [study.EARLY - 1, study.EARLY, study.CUTOFF, study.START, study.V5_CUTOFF]
    return [
        f"u,b{period}_{i},4,{stamp}\n".encode()
        for period, (stamp, count) in enumerate(zip(dates, counts, strict=True))
        for i in range(count)
    ]


def test_fresh_readers_cannot_be_members_of_previous_raw_groups():
    assert study.cohort(_events(25, 23, 0, 0, 0), set()) is None  # short
    assert study.cohort(_events(25, 16, 0, 0, 8), set()) is None  # judged
    assert study.cohort(_events(25, 75, 0, 0, 8), set()) is None  # long
    events = _events(25, 0, 0, 0, 24)
    inventory = {f"b4_{i}" for i in range(24)}
    assert study.cohort(events, inventory) is None  # prior fixed inventory
    inventory.remove("b4_0")
    assert study.cohort(events, inventory)[0] == "active"
    assert study.cohort(events, inventory) == study.cohort(events[::-1], inventory)
    assert study.cohort(_events(25, 17, 7, 0, 0), set())[0] == "earlier"
    assert study.cohort(_events(24, 0, 1, 1, 23), set())[0] == "recent"
    with pytest.raises(ValueError, match="partition"):
        study.collect(Path("never-read"), ("unknown",))


def test_books_uses_disjoint_review_counts_and_keeps_calendar_days_intact():
    assert study.books_events(_events(24, 0, 0, 0, 24)) is None
    assert study.books_events(_events(25, 0, 0, 0, 24)) is None
    first = _events(26, 0, 0, 0, 23)
    eligible = study.books_events(first)
    assert eligible is not None and eligible == study.books_events(first[::-1])
    rows, catalog = [], {}
    for reader in range(study.BLOCK):
        events = []
        for i in range(49):
            key = f"book{reader}_{i}"
            catalog[key] = {"title": f"Journey {key}", "author": f"Author {key}"}
            day = 24 if i == 25 else i
            events.append((study.EARLY + day * study.DAY_MS + i, key, 4))
        rows.append((study.reader_key(str(reader)), events))
    trials, counts = study.prepare(rows, catalog, "books")
    assert counts["trials"] == study.BLOCK
    for trial in trials:
        assert len(trial.history) == 26 and len(trial.target) == 23
        assert trial.history[-1][0] // study.DAY_MS < min(e[0] for e in trial.target) // study.DAY_MS


def test_group_sampling_and_metrics_do_not_depend_on_missing_ratings():
    group, catalog = [], {}
    for reader in range(study.BLOCK + 1):
        events = []
        for i in range(49):
            key = f"r{reader}z{i}"
            catalog[key] = {
                "title": f"Islands of {key}", "author": f"River {key}",
                "genres": ["Mystery"], "description": "",
            }
            date = study.V5_CUTOFF + (i - 25) * 1000
            events.append((date, key, 5 if i % 3 else 2))
        group.append((study.reader_key(str(reader)), events))
    trials, counts = study.prepare(group, catalog, "active")
    assert counts["excluded_tail"] == 1
    assert len(trials) == study.BLOCK
    assert all(len(t.history) == 25 and len(t.target) == 24 and len(t.pool) == 56 for t in trials)
    flipped = [(reader, [(t, k, 6 - s) for t, k, s in events]) for reader, events in group]
    assert [t.pool for t in trials] == [t.pool for t in study.prepare(flipped, catalog, "active")[0]]
    rows, totals = study.evaluate(trials, catalog)
    report = study.summarize_groups(rows, totals, 32)
    assert report["counts"]["targets"] == 24 * study.BLOCK
    assert report["challenger"]["auc"]["readers"] == study.BLOCK
    assert report["challenger"]["hits"]["vs_v6"]["draws"] == 32
    assert 0 <= report["challenger"]["observed_high3"]["v6"] <= 3
    with pytest.raises(ValueError, match="complete blocks"):
        study.evaluate(trials[1:], catalog)


def test_embedding_subsample_preserves_inventory_groups():
    labels = list(range(study.BLOCK * 20))
    sample = study.sample_blocks(labels, 3)
    assert sample == study.sample_blocks(labels, 3)
    assert len(set(sample)) == 3 * study.BLOCK
    for i in range(0, len(sample), study.BLOCK):
        assert sample[i] % study.BLOCK == 0
        assert sample[i:i + study.BLOCK] == labels[sample[i]:sample[i] + study.BLOCK]
    assert study.sample_blocks(labels, 0) == study.sample_blocks(labels, 20) == labels
    with pytest.raises(ValueError, match="block"):
        study.sample_blocks(labels[1:], 3)


def test_long_history_intervals_keep_short_readers_out_of_the_denominator():
    lengths = [25, 251] + [250] * (study.BLOCK - 2)
    records = [
        {"v6": {"hits": 2}, "calibrated": {"hits": 4 if n > 250 else 0}}
        for n in lengths
    ]
    report = study.long_history_summary(records, lengths, 20)
    assert report["readers"] == 1 and report["max_history"] == 251
    assert report["metrics"]["hits"]["vs_v6"]["ci95"] == [2.0, 2.0]
    assert study.long_history_summary(records, [250] * study.BLOCK, 20) == {"readers": 0}


def _preferences(rows):
    ratings = np.array([row["rating"] for row in rows], dtype=float)
    return RatingPreferences.from_reads(rows, ratings, title_interests=True), ratings


def test_joint_support_requires_a_real_subject_and_a_title_word_in_the_same_book():
    rows = [
        {"title": "Silent Harbor", "genres": ["Mystery"], "rating": 5},
        {"title": "Golden Dunes", "genres": ["Romance"], "rating": 1},
        {"title": "Forest", "genres": ["Fiction", "Kindle Store"], "rating": 5},
    ]
    prefs, ratings = _preferences(rows)
    assert prefs._joint_support("Silent Dunes", ["mystery"], (), ratings) == pytest.approx(1 / 1.2)
    assert prefs._joint_support("Silent", ["romance"], (), ratings) == 0
    assert prefs._joint_support("Golden", ["romance"], (), ratings) < 0
    assert prefs._joint_support("Silent Harbor", ["mystery"], (0,), ratings) == 0
    assert prefs._joint_support("Forest", ["fiction", "kindle store"], (), ratings) == 0
    subset = prefs.subset([1, 0], ratings[[1, 0]])
    assert subset._joint_support("Golden", ["romance"], (), ratings[[1, 0]]) < 0


@pytest.mark.parametrize(("rating", "label"), [(5, "highly"), (1, "poorly")])
def test_shared_genre_subtitle_is_only_a_word_match(rating, label):
    book = {"title": "Midnight Lake: A Cozy Mystery", "genres": ["Mystery"]}
    rows = [
        {"title": "Green Hill: A Cozy Mystery", "genres": ["Mystery"], "rating": rating},
        *({"title": f"Voyage {i}", "genres": ["Adventure"], "rating": 3} for i in range(39)),
    ]
    prefs, ratings = _preferences(rows)
    points, reason = prefs.adjustment(
        book, ratings, float(ratings.mean()), (), (), use_interests=True, calibrated=True
    )
    assert points * (rating - 3) > 0
    assert f"topic and a title word with a book you rated {label}" in reason


def test_short_history_and_community_matches_keep_the_existing_rule():
    book = {"title": "Silent Shore", "genres": ["Mystery"]}
    rows = [{"title": f"Silent Ponds {i}", "genres": ["Mystery"], "rating": 4} for i in range(40)]
    for length, enabled in [(40, False), (10, True), (40, True)]:
        prefs, ratings = _preferences(rows[:length])
        args = (book, ratings, 4, (), ())
        original = prefs.adjustment(*args, use_interests=enabled)
        changed = prefs.adjustment(*args, use_interests=enabled, calibrated=True)
        if length == 40 and enabled:
            other = dict(book, title="Crimson Ridge")
            assert changed[0] > prefs.adjustment(other, *args[1:], use_interests=True, calibrated=True)[0]
            assert "title" in changed[1]
            assert prefs.adjustment(
                *args, use_interests=True, calibrated=True, semantic=True, stronger_dislike=True
            )[0] == 0
        else:
            assert changed == original
