"""Regression coverage for the established-reader study. No model downloads."""
from datetime import date, timedelta
import math

import numpy as np
import pytest

from afterword_engine.ranking import rank_candidates_with_profile
from afterword_engine.read_profile import prepare_read_profile, rehydrate_read_profile_rows
from afterword_engine.reader_response import MAX_HISTORY, ReaderResponse


def _reads(n):
    return [
        {"id": n - i, "title": f"Atlas {i}", "author": f"Writer {i}", "rating": 3,
         "read_at": str(date(2020, 1, 1) - timedelta(days=i))}
        for i in range(n)
    ]


def _profile(history, *, slim=False, semantic=False):
    return prepare_read_profile(
        history, {r["id"]: [1., 0.] for r in history},
        exact_words=not semantic, semantic_interests=semantic, retain_full_rows=not slim,
    )


def _score(profile, *, active=True, exclude=False, **fields):
    candidate = {
        "id": 500, "title": "Secluded Archipelago", "author": "Writer 0",
        "catalog_confidence": 1., "status": "recommended", **fields,
    }
    return rank_candidates_with_profile(
        profile, [candidate], [[0., 1.]], publication_era=False, reader_response=active,
        reader_interests=True, calibrated_topics=True, replay_reference_signals=True,
        exclude_candidate_identity=exclude,
    )[0]["score"]


def test_chronology_and_subsets_in_full_and_slim_profiles():
    reads = _reads(134)
    reads[0]["read_at"] = "2020-01-01T13:43:12Z"
    reads[1]["read_at"] = "2020-01-01T12:43:12Z"
    reads[2]["read_at"] = None
    reads[40]["read_at"] = reads[41]["read_at"]
    reads[3]["rating"] = 5
    reads.reverse()
    full = _profile(reads)
    slim = _profile(reads, slim=True)
    assert slim.history_rows is None
    restored = rehydrate_read_profile_rows(slim, reads)
    assert full.recent_titles == slim.recent_titles == restored.recent_titles
    ids = [full.history_read_ids[i] for i, _ in full.recent_titles]
    assert ids[:3] == [134, 133, 131]
    assert ids[-1] == 132
    assert ids.index(93) < ids.index(94)
    for p in (full, slim, restored):
        subset = p.subset([i for i, v in enumerate(p.history_read_ids) if v < 132], retain_full_rows=False)
        assert subset.recent_titles == _profile(reads[:131]).recent_titles
        assert _score(subset, author="Writer 3") == _score(_profile(reads[:131]), author="Writer 3")


def test_exclude_before_selecting_and_centering():
    reads = _reads(130)
    reads[0]["rating"] = 1
    reads[128]["rating"] = 5
    p = _profile(reads)
    assert p.size == len(reads)
    before = ReaderResponse.fit(p, (), semantic=False)
    without = ReaderResponse.fit(p, [129], semantic=False)
    assert before is not None and without is not None
    assert len(before.ids) == len(without.ids) == MAX_HISTORY
    assert 129 in before.ids and 1 not in before.ids
    assert 129 not in without.ids and 1 in without.ids
    expected = ReaderResponse.fit(_profile(reads[1:]), (), semantic=False)
    assert expected is not None
    assert without.ids == expected.ids
    np.testing.assert_allclose(without.direction, expected.direction)
    np.testing.assert_allclose(without.relative, expected.relative)


def test_active_only_with_25_distinct_usable_ratings():
    reads = _reads(25)
    reads[0]["rating"] = 5
    alias = dict(reads[0], id=100, rating=1, read_at="2010-03-09")
    excluded = dict(reads[7], id=111, title="Other", exclude_from_recommendations=1)
    short = _profile([*reads[:-1], alias, excluded])
    assert ReaderResponse.fit(short, (), semantic=False) is None
    current = _profile([*reads, alias])
    assert current.size == 25
    assert _score(current) > _score(current, active=False)
    assert _score(current, title="Atlas 0", exclude=True) == _score(
        current, title="Atlas 0", active=False, exclude=True,
    )
    # An exact work lookup already gets its own calibration.
    reference = {"match": "work", "points": 2}
    assert _score(current, book_reference=reference) == _score(current, active=False, book_reference=reference)


@pytest.mark.parametrize("rating, sign", [(5, 1), (3.5, 1), (2.5, -1), (1, -1)])
def test_direct_and_title_response_are_bounded_and_signed(rating, sign):
    reads = _reads(25)
    reads[0].update(title="Axolotl", rating=rating)
    profile = _profile(reads)
    response = ReaderResponse.fit(profile, (), semantic=False)
    assert response is not None
    v = np.zeros(len(reads))
    assert 0 < sign * response.points({}, profile.contributor_keys[24], v) <= 4
    assert 0 < sign * response.points({"title": "Axolotl"}, [], v) <= 4
    assert 0 < sign * response.points({"description": "Axolotl feeding. " * 10}, [], v) <= 4
    assert response.points({"title": "Axolotls", "description": "Axolotl"}, [], v) == 0


def test_correlated_titles_share_one_regularized_fit():
    history = _reads(25)
    for read in history[:5]:
        read.update(title="Isopods", rating=5)
    model = ReaderResponse.fit(_profile(history), (), semantic=False)
    assert model is not None
    # Five identical unit title vectors, separate contributors (one extra
    # diagonal unit), and two units of regularization.
    relative = .5 * (1 - 5/25) + .3 * (5 - 3.4)
    predicted = 5 * (.5 + 2 * relative) / (5 + 1 + 2)
    assert model.points({"title": "Isopods"}, [], np.zeros(25)) == pytest.approx(
        4 * math.tanh(3 * predicted),
    )


def test_multiple_contributors_share_unit_weight():
    reads = _reads(25)
    reads[0].update(author="Finn Grey", additional_authors="Eli Cooper", rating=5)
    profile = _profile(reads)
    assert _score(profile, author="Eli Cooper") > _score(profile, author="Eli Cooper", active=False)
    model = ReaderResponse.fit(profile, (), semantic=False)
    assert model is not None
    keys = sorted(profile.contributor_keys[24])
    assert len(keys) == 2
    squared = sum(model.contributors[key][0] ** 2 for key in keys)
    assert squared == pytest.approx(1.)
    v = np.zeros(25)
    assert 0 < model.points({}, keys[:1], v) < model.points({}, keys, v)


def test_semantic_adjustment_respects_sign_and_has_no_absolute_vote():
    reads = _reads(25)
    reads[0].update(title="Axolotl", rating=5)
    profile = _profile(reads, semantic=True)
    model = ReaderResponse.fit(profile, (), semantic=True)
    assert model is not None
    similar = np.zeros(25)
    similar[24] = .8
    positive = model.points({}, (), similar)
    assert positive > 0
    assert model.points({}, (), -similar) == pytest.approx(-positive)
    assert model.points({}, (), .2 * similar) < .01 * positive
    for item in reads:
        item["rating"] = 5
    constant = ReaderResponse.fit(_profile(reads, semantic=True), (), semantic=True)
    assert constant is not None
    assert constant.points({}, (), similar) == pytest.approx(0.)


def test_disabled_by_default_and_no_candidate_supplied_signal():
    reads = _reads(25)
    reads[0]["rating"] = 5
    profile = _profile(reads)
    candidate = {"id": 77, "title": "Corvids", "author": "Writer 0", "catalog_confidence": 1.}

    def score(**options):
        return rank_candidates_with_profile(
            profile, [candidate], [[0., 1.]], publication_era=False, **options,
        )[0]["score"]

    expected = score()
    candidate.update(reader_response={"points": 50})
    assert expected == score() == score(reader_response=False) < score(reader_response=True)
