"""Per-read evidence for a small rated history."""

from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest

from afterword_engine.book_reference import load_book_reference
from afterword_engine.open_catalog import load_open_catalog
from afterword_engine.ranking import rank_candidates_with_profile
from afterword_engine.read_profile import prepare_read_profile, rehydrate_read_profile_rows
from afterword_engine.reader_model import load_reader_model
from afterword_engine.short_neighbors import ShortNeighbors
from afterword_engine.similar_books import _features


def _history(n, first=5):
    return [
        {"id": i + 1, "title": "Celadon Sirens" if i == 0 else f"Unrelated {i}",
         "author": f"Archivist {i}", "rating": first if i == 0 else 2.5,
         "catalog_subjects": ["Sports"], "catalog_synopsis": "a private note"}
        for i in range(n)
    ]


def _candidate(**kwargs):
    return dict({"id": 20, "title": "Celadon Festival", "author": "Other Writer",
                 "catalog_confidence": 1., "description": "Songs"}, **kwargs)


def _profile(rows, *, local=True, full=True):
    return prepare_read_profile(
        rows, [[1., 0.]] * len(rows), exact_words=local, retain_full_rows=full, semantic_interests=not local,
    )


def _rank(profile, candidates, *, enabled=True, exclude=False, **changes):
    options = dict(
        publication_era=False, short_neighbors=enabled, book_reference=load_book_reference(),
        reader_model=load_reader_model(), open_catalog=load_open_catalog(), exclude_candidate_identity=exclude,
        reader_interests=True, short_local_history_through=6, calibrated_topics=True,
    )
    return rank_candidates_with_profile(
        profile, candidates, [[1., 0.]] * len(candidates), **(options | changes),
    )


@pytest.mark.parametrize("local", [True, False])
@pytest.mark.parametrize("size", [0, 1, 2, 3, 4, 5, 6, 7, 8])
def test_effective_distinct_history_gate_and_signed_evidence(local, size):
    for stars, direction in [(1, -1), (5, 1)]:
        reads = _history(size, stars)
        profile = _profile(reads + reads[:1], local=local)
        assert profile.size == size
        current = _rank(profile, [_candidate()])[0]
        previous = _rank(profile, [_candidate()], enabled=False)[0]
        assert "neighbor_signal" not in previous
        if 2 <= size <= 6:
            points = current["neighbor_signal"]["points"]
            assert 0 < direction * points <= 12
            assert direction * (current["score"] - previous["score"]) > 0
        else:
            assert current == previous


def test_compact_subset_and_rehydration_match_full_profile():
    rows = _history(4)
    rows[0]["additional_authors"] = ["Second Credit"]
    profile = _profile(rows, full=False)
    assert profile.history_rows is None
    candidates = [_candidate(author="Second Credit"), _candidate(id=21)]
    expected = _rank(_profile(rows), candidates)
    assert _rank(profile, candidates) == expected
    assert _rank(rehydrate_read_profile_rows(profile, rows), candidates) == expected
    pos = profile.history_read_ids.index(1)
    other = profile.history_read_ids.index(4)
    reduced = profile.subset([pos, other])
    assert _rank(reduced, candidates) == _rank(_profile([rows[0], rows[3]]), candidates)


@pytest.mark.parametrize("size", [1, 2, 3, 4, 6, 7])
def test_exclusion_matches_refit_on_the_other_books(size):
    reads = _history(size)
    candidate = _candidate()
    matching = {**candidate, "rating": 1}
    target = _rank(_profile([*reads, matching], full=False), [candidate], exclude=True)[0]
    expected = _rank(_profile(reads), [candidate])[0]
    assert target.get("neighbor_signal") == expected.get("neighbor_signal")
    assert target["score"] == expected["score"]


def test_candidate_cannot_inject_signal_or_use_unverified_identity():
    profile = _profile(_history(2))
    injected = _candidate(neighbor_signal={"points": 80})
    clean = _candidate()
    for extra in ({}, {"enabled": False}, {"rating_preferences": False},
                  {"book_reference": None}, {"open_catalog": None}):
        assert _rank(profile, [injected], **extra) == _rank(profile, [clean], **extra)
    unknown = _candidate(catalog_confidence=0.)
    assert _rank(profile, [unknown])[0]["score"] == _rank(profile, [unknown], enabled=False)[0]["score"]


def test_missing_reference_keeps_v10_word_confirmation():
    profile = _profile(_history(4))
    candidate = _candidate()
    for missing in ({"reader_model": None}, {"book_reference": None}, {"open_catalog": None},
                    {"open_catalog": replace(load_open_catalog(), library=None)}):
        actual = _rank(profile, [candidate], **missing)
        assert "neighbor_signal" not in actual[0]
        assert actual == _rank(profile, [candidate], enabled=False, **missing)


def test_short_neighbors_are_independent_of_pool_and_ignore_read_blurbs_and_labels():
    reads = _history(3)
    profile = _profile(reads)
    expected = _rank(profile, [_candidate()])[0]
    more = [_candidate(id=i) for i in range(21, 80)]
    together = _rank(profile, [_candidate(), *more])
    assert together[0] == expected
    reference = load_book_reference()
    catalog = load_open_catalog()
    neighbors = ShortNeighbors.fit(profile, reference, catalog)
    for seed, row in zip(neighbors.seeds, profile.history_rows, strict=True):
        bare = {**row, "catalog_subjects": [], "catalog_synopsis": None}
        assert seed.features == dict(_features(bare, catalog))
    note = _candidate(title="Private note", description="Supports sports")
    assert _rank(profile, [note])[0]["neighbor_signal"]["points"] == 0


def test_affinity_uses_only_author_fallbacks():
    # Two exact work rows followed by two author centroids.
    reference = SimpleNamespace(books=(1, 2), choice=np.array([
        [1., 0.], [1., 0.], [0.4, 0.], [0.6, 0.], [-1., 0.],
    ]))
    neighbors = ShortNeighbors(reference, None, ())
    assert neighbors._affinity(0, 1) == 0
    assert neighbors._affinity(0, 2) == neighbors._affinity(2, 0) == pytest.approx(.1)
    assert neighbors._affinity(3, 2) == pytest.approx(.03)
    assert neighbors._affinity(None, 1) == neighbors._affinity(2, None) == 0
    assert neighbors._affinity(0, 4) == 0
