"""Synthetic score regressions for the first local history comparison."""
import pytest

from afterword_engine.ranking import (
    _first_rating_confidence,
    _first_reference_points,
    rank_candidates_with_profile,
)
from afterword_engine.read_profile import prepare_read_profile


def _profile(reads, *, local=True):
    return prepare_read_profile(
        reads, [[1.0, 0.0]] * len(reads), exact_words=local, semantic_interests=not local,
    )


def _rank(profile, candidate, mode=None, **options):
    kwargs = {
        "publication_era": False,
        "reader_interests": True,
        "calibrated_topics": True,
        "min_personal_ratings": 10,
        "short_local_history_through": 6,
        "first_local_history": mode,
        **options,
    }
    return rank_candidates_with_profile(profile, [candidate], [[0.0, 1.0]], **kwargs)[0]


def _anchor(i=0, rating=5):
    return {"id": 10 + i, "title": f"Island {i}", "author": f"Writer {i}",
            "description": "asteroid", "rating": rating}


def _weak_candidate(**kwargs):
    return {"id": 99, "title": "Another Voyage", "author": "Other Writer", "catalog_confidence": 1.0,
            "description": "asteroid " + " ".join(f"unrelated{i}" for i in range(100)), **kwargs}


@pytest.mark.parametrize("stars", [1, 5])
@pytest.mark.parametrize("size", [1, 2, 3])
def test_weak_word_match_shrinks_toward_neutral_and_strong_match_does_not(stars, size):
    profile = _profile([_anchor(i, stars) for i in range(size)])
    weak = _weak_candidate()
    strong = _weak_candidate(description="asteroid asteroid asteroid asteroid")
    weak_similarity, strong_similarity = profile.words.similarities([weak, strong])[:, 0]
    assert 0 < weak_similarity < .2 < strong_similarity
    baseline = _rank(profile, weak)["score"]
    adjusted = _rank(profile, weak, "word")["score"]
    assert (adjusted - baseline) * (stars - 3) < 0
    assert _rank(profile, strong, "word")["score"] == _rank(profile, strong)["score"]


@pytest.mark.parametrize("stars", [1, 5])
def test_personal_confidence_recovers_signed_direct_evidence(stars):
    read = {"id": 1, "title": "Distant Lanterns", "author": "Writer Zero", "rating": stars}
    profile = _profile([read])
    candidate = {"id": 2, "title": "Fallen Lanterns", "author": "Writer Zero", "catalog_confidence": 1.0}
    word = _rank(profile, candidate, "word")["score"]
    personal = _rank(profile, candidate, "personal")["score"]
    assert (personal - word) * (stars - 3) > 0
    assert _rank(profile, candidate, "full")["score"] == personal
    limited = {**candidate, "catalog_confidence": 0.0}
    assert _rank(profile, limited, "personal")["score"] == _rank(profile, limited, "word")["score"]
    rich = {**candidate, "description": "lantern " * 100, "genres": ["Fantasy", "Mystery", "History", "Romance"]}
    assert _rank(profile, rich, "personal")["score"] == _rank(profile, rich, "word")["score"]


@pytest.mark.parametrize("mode", ["word", "personal", "full"])
@pytest.mark.parametrize("size", [4, 6, 10])
def test_longer_histories_and_disabled_or_semantic_preferences_match_v10(mode, size):
    reads = [_anchor(i) for i in range(size)]
    candidate = _weak_candidate()
    profile = _profile(reads)
    assert _rank(profile, candidate, mode)["score"] == _rank(profile, candidate)["score"]
    small = _profile(reads[:2])
    assert _rank(small, candidate, mode, rating_preferences=False)["score"] == _rank(
        small, candidate, rating_preferences=False
    )["score"]
    semantic = _profile(reads[:2], local=False)
    assert _rank(semantic, candidate, mode)["score"] == _rank(semantic, candidate)["score"]


@pytest.mark.parametrize("excluded_count", [1, 2])
@pytest.mark.parametrize("remaining", [0, 1, 3, 4])
def test_gate_uses_effective_count_after_identity_exclusions(excluded_count, remaining):
    bridge = [
        {"id": 1, "title": "Comet Ledger", "author": "Nora Jones", "isbn": "9780306406157", "rating": 1},
        {"id": 2, "title": "Desert Garden", "author": "Mara Ray", "openlibrary_work_id": "/works/OL314159W",
         "rating": 1},
    ][:excluded_count]
    # One candidate can resolve to separate prior rows through an ISBN and a work ID.
    candidate = _weak_candidate(title="Desert Garden", author="Mara Ray", isbn13="9780306406157")
    if excluded_count == 2:
        candidate["quality_openlibrary_work_id"] = "/works/OL314159W"
    reads = bridge + [_anchor(i) for i in range(remaining)]
    profile = _profile(reads)
    assert len(profile.history_matcher.matching_indices(candidate)) == excluded_count
    with_exclusions = [_rank(profile, candidate, mode, exclude_candidate_identity=True)["score"]
                       for mode in (None, "word")]
    if remaining:
        rebuilt = _profile(reads[excluded_count:])
        assert with_exclusions == [_rank(rebuilt, candidate, mode, exclude_candidate_identity=True)["score"]
                                   for mode in (None, "word")]
    if 1 <= remaining <= 3:
        assert with_exclusions[1] < with_exclusions[0]
    else:
        assert with_exclusions[1] == with_exclusions[0]


@pytest.mark.parametrize("points", [-30.0, -6.0, -2.0, 0.0, 2.0, 6.0, 30.0])
def test_first_rating_confidence_is_bounded_and_symmetric(points):
    text, identity = .25, .9
    confidence = _first_rating_confidence(text, identity, points)
    assert text <= confidence <= identity
    assert confidence == pytest.approx(_first_rating_confidence(text, identity, -points))
    assert abs((confidence - text) * points) <= 6 * (identity - text)
    assert _first_rating_confidence(text, 0.0, points) == text
    assert _first_rating_confidence(.9, .25, points) == .9


@pytest.mark.parametrize("has_work,limit", [(False, 6.0), (True, 22.0)])
@pytest.mark.parametrize("points", [-5.0, -2.0, 0.0, 2.0, 5.0])
def test_reference_helper_retains_caps_and_limits_adjustment(has_work, limit, points):
    result = _first_reference_points(points, 1.0, has_work)
    assert -limit <= result <= limit
    assert -3.0 <= result - points <= 2.0
    assert (result - points) * points >= 0
    assert _first_reference_points(points, 0.0, has_work) == points
    assert _first_reference_points(limit, 1.0, has_work) == limit
    assert _first_reference_points(-limit, 1.0, has_work) == -limit


def test_first_reference_keeps_stronger_archived_calibration():
    assert _first_reference_points(30.0, 1.0, True) == 30.0


@pytest.mark.parametrize("match,points", [("author", -5.0), ("author", 5.0), ("work", -5.0), ("work", 5.0)])
def test_archive_reference_adjustment_is_applied_once(match, points):
    profile = _profile([_anchor()])
    plain = {"id": 99, "title": "Quiet Harbor", "author": "Other Writer", "catalog_confidence": 1.0}
    archived = {**plain, "book_reference": {"match": match, "points": points}}
    # An injected archive signal is ignored unless replay was explicitly enabled.
    assert _rank(profile, archived, "full")["score"] == _rank(profile, plain, "full")["score"]
    without = _rank(profile, plain, "full", replay_reference_signals=True)
    word = _rank(profile, archived, "word", replay_reference_signals=True)
    full = _rank(profile, archived, "full", replay_reference_signals=True)
    confidence = max(without["metadata_confidence"], 1.0) if match == "work" else without["metadata_confidence"]
    original_points = points * confidence
    assert word["score"] - without["score"] == pytest.approx(original_points, abs=.1)
    assert full["score"] - without["score"] == pytest.approx(
        _first_reference_points(original_points, 1.0, match == "work"), abs=.1
    )
    assert full["book_reference"] == archived["book_reference"]


@pytest.mark.parametrize("match,limit", [("author", 6.0), ("work", 22.0)])
@pytest.mark.parametrize("sign", [-1, 1])
def test_full_mode_preserves_existing_reference_cap_in_score(match, limit, sign):
    profile = _profile([_anchor()])
    candidate = {"id": 99, "title": "Quiet Harbor", "author": "Other Writer", "catalog_confidence": 1.0,
                 "description": "unrelated " * 100, "genres": ["Fantasy", "Mystery", "History", "Romance"],
                 "book_reference": {"match": match, "points": sign * limit}}
    word = _rank(profile, candidate, "word", replay_reference_signals=True)
    full = _rank(profile, candidate, "full", replay_reference_signals=True)
    assert word["metadata_confidence"] == 1
    assert full["score"] == word["score"]
