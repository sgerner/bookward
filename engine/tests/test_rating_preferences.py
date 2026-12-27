"""Reader-relative features should survive batching and honest leave-one-out replay."""

import numpy as np
import pytest

from afterword_engine.ranking import rank_candidates, rank_candidates_with_profile
from afterword_engine.rating_preferences import RatingPreferences
from afterword_engine.read_profile import prepare_read_profile, rehydrate_read_profile_rows
from afterword_engine.scoring import document


def _read(index, rating, *subjects, **fields):
    return {
        "id": index, "title": f"Work {index}", "author": f"Writer {index}",
        "rating": rating, "catalog_subjects": list(subjects), **fields,
    }


def _query(*genres, **fields):
    return {"id": 90, "title": "Across the Marsh", "author": "New Author", "genres": list(genres), **fields}


def _score(history, candidate, **kwargs):
    return rank_candidates(history, [[0, 1]] * len(history), [candidate], [[1, 0]], **kwargs)[0]


def test_same_unknown_author_opposite_readers_and_bounded_support():
    history = [
        _read(1, 4.5, "ARCHÉOLOGY", "Archeology", "Fiction"),
        _read(2, 5, "Archeology"), _read(3, 1, "Horror"), _read(4, 1.5, "Horror"),
    ]
    query = _query("archeology")
    baseline = _score(history, query, rating_preferences=False)
    high = _score(history, query)
    low = _score([{**book, "rating": 6 - book["rating"]} for book in history], query)
    # Two distinct books, 3.5 stars above the reader's mean in total, with eight prior books.
    assert high["score"] == baseline["score"] + 7
    assert low["score"] == baseline["score"] - 7
    assert any("“Archeology” are above" in text for text in high["explanation"])
    assert any("“Archeology” are below" in text for text in low["explanation"])
    assert _score(history, _query("Archeology", "ARCHÉOLOGY", "Fiction"))["score"] == high["score"]
    assert _score(history, _query("Horror", "Archeology"))["score"] == baseline["score"]
    sparse = _query("Archeology", catalog_confidence=0)
    movement = _score(history, sparse)["score"] - _score(history, sparse, rating_preferences=False)["score"]
    assert 0 < movement < 1


def test_mixed_author_ratings_are_separated_by_series_and_contributor():
    history = [
        _read(1, 5, title="The Mill (Old Road, #1)", author="Jill North"),
        _read(2, 1, title="Rook (Dark Night, #1)", author="Jill North"),
        _read(3, 3),
    ]
    first = _query(title="Brick (Old Road, #2)", author="Jill North")
    second = _query(title="Queen (Dark Night, #2)", author="Jill North")
    unrelated = _query(title=first["title"], author="Pat Green")
    assert _score(history, first)["score"] == 58
    assert _score(history, second)["score"] == 30
    assert _score(history, unrelated)["score"] == 42
    assert any("this series" in reason for reason in _score(history, first)["explanation"])
    # Additional matches to a co-written book cannot duplicate its weight.
    history[0]["additional_authors"] = "Maya West"
    joint = {**first, "additional_authors": "Maya West"}
    assert _score(history, joint)["score"] == _score(history, first)["score"]


def test_only_an_explicit_adjacent_sequel_to_a_liked_numbered_work_gets_priority():
    author = "Kerry Stone"
    first = _read(1, 4.5, title="Trail (The March, #1)", author=author)
    second = _query(title="Foothills (The March, #2)", author=author)
    later = _query(title="Upper Pass (The March, #4)", author=author)
    interlude = _query(title="Brook (The March, #1.5)", author=author)
    assert _score([first], second)["score"] == _score([first], later)["score"] + 4
    assert _score([first], interlude)["score"] == _score([first], later)["score"]
    for history in (
        [{**first, "rating": 3}],
        [{**first, "author": "A Different Author"}],
        [{**first, "title": "Trail (Another Saga, #1)"}],
        [{**first, "title": "Trail (The March, #1.5)"}],
        [first, {**later, "rating": 5}],
    ):
        assert not any("previous numbered" in r for r in _score(history, second)["explanation"])
    target = {**second, "rating": 1}
    assert _score([first, target], second, exclude_candidate_identity=True) == _score([first], second)


def test_no_new_topic_signal_from_singletons_formats_invalid_or_repeated_editions():
    history = [
        _read(1, 5, "Fiction", "Paperback", "Birds", read_at="2024-02-02"),
        _read(2, 5, "Paperback", "Fiction"),
        _read(3, 1, "Travel"),
        _read(4, None, "Birds"),
        _read(5, 1, "Birds", title="Work 1 (Unabridged)", author="Writer 1", read_at="2020-01-01"),
    ]
    query = _query("Birds", "Paperback", "Fiction")
    for rows in ([], history[:1], history[:2], history):
        assert _score(rows, query) == _score(rows, query, rating_preferences=False)
    assert document(history[0]) == document({**history[0], "catalog_subjects": []})


def test_every_held_out_feature_equals_deleting_the_book_before_building_the_profile():
    others = [
        _read(1, 2, "Poetry", author="Maya West", title="A Hill (Dusk, #1)"),
        _read(2, 5, "Poetry"),
        _read(3, 4, "Drama"),
        _read(4, 3, "Drama"),
    ]
    query = _query("Poetry", title="A Valley (Dusk, #2)", author="Maya West")
    expected = _score(others, query)
    for rating in (0.5, 3, 5):
        target = {**query, "rating": rating, "catalog_subjects": ["Poetry"]}
        profile = prepare_read_profile([target, *others], [[1, 0]] + [[0, 1]] * 4, retain_full_rows=False)
        actual = rank_candidates_with_profile(
            profile, [query], [[1, 0]], exclude_candidate_identity=True
        )[0]
        assert actual == expected
        assert profile.history_rows is None
        with pytest.raises(TypeError):
            profile.preferences.totals["poetry"] = (9, 45)
        subset = profile.subset([0, 1, 2, 3])
        assert rank_candidates_with_profile(subset, [query], [[1, 0]])[0] == expected
        rehydrated = rehydrate_read_profile_rows(profile, [target, *others])
        assert rehydrated.preferences == profile.preferences


def test_many_overlapping_features_are_capped_before_catalog_shrinkage():
    labels = ["Ships", "Pirates", "Ocean", "Navy", "Adventure", "Sea", "Survival"]
    history = [_read(i, 5, *labels) for i in range(30)] + [_read(i, 1) for i in range(30, 60)]
    ratings = np.array([r["rating"] for r in history])
    evidence = RatingPreferences.from_reads(history, ratings)
    assert evidence.adjustment(_query(*labels), ratings, 3.0, (), ())[0] == 18
    assert evidence.adjustment(_query(*labels), ratings, 1.0, (), tuple(range(30))) == (0.0, "")


def test_consistent_author_interest_survives_an_unrelated_all_favorites_history():
    query = _query(author="Maya West")
    for size in (1, 100):
        ratings = np.full(size, 5.0)
        reads = [{"title": str(i), "author": "Maya West" if not i else "Another Author"} for i in range(size)]
        features = RatingPreferences.from_reads(reads, ratings)
        assert features.adjustment(query, ratings, 5, (0,), (), use_interests=True) == (6, "")
        assert features.adjustment(query, ratings, 5, (0,), ()) == (0, "")


def test_repeat_author_support_requires_consistent_reader_relative_likes_and_respects_caution():
    def adjustment(stars, *, scale=1.0, **options):
        history = [_read(i, s, author="Vera North") for i, s in enumerate(stars)]
        ratings = np.asarray(stars)
        return RatingPreferences.from_reads(history, ratings).adjustment(
            _query(author="Vera North"), ratings, 4.0, tuple(range(len(stars))), (),
            use_interests=True, repeat_author_scale=scale, **options,
        )[0]

    assert adjustment([4, 4], scale=0) == 6
    assert adjustment([4, 4]) == pytest.approx(6 + 2 * np.log2(3))
    assert adjustment([4, 4, 4], scale=0.25) == 7
    assert adjustment([4] * 20) == 12
    assert adjustment([4] * 20, semantic=True) == 6
    assert adjustment([4] * 20, semantic=True, stronger_dislike=True) == 0
    for history in ([5], [5, 3], [5, 1], [3.5, 4]):
        assert adjustment(history) == adjustment(history, scale=0)


def test_v6_repeat_author_uses_distinct_works_and_excludes_the_target():
    author = "Vera North"
    known = [_read(1, 5, author=author), _read(2, 5, author=author)]
    history = known + [_read(i, 5) for i in range(3, 101)]
    book = _query(author=author, catalog_confidence=1.0, description="Wind on the water. " * 20)
    v6 = {"reader_interests": True, "exact_words": True}
    legacy = _score(history, book, exact_words=True)
    current = _score(history, book, **v6)
    assert current["score"] > legacy["score"]
    assert _score(history + [{**known[0], "id": 200}], book, **v6)["score"] == current["score"]
    excluded = _score(history + [{**book, "id": 201, "rating": 1}], book, exclude_candidate_identity=True, **v6)
    assert excluded["score"] == current["score"]
    assert _score(history[1:], book, **v6)["score"] == _score(history[1:], book, exact_words=True)["score"]


def test_local_interest_uses_single_likes_and_dislikes_without_leaking_a_held_out_work():
    query = _query("Birdwatching")
    rows = [_read(1, 5, "Birdwatching"), _read(2, 1, "Birdwatching")]
    wanted = _score(rows[:1], query, exact_words=True)
    avoided = _score(rows[1:], query, exact_words=True)
    balanced = _score(rows, query, exact_words=True)
    assert wanted["score"] > balanced["score"] == 54 > avoided["score"]
    assert any("liked a book tagged" in line for line in wanted["explanation"])
    assert any("rated a book tagged" in line for line in avoided["explanation"])
    assert _score(
        [rows[0], {**query, "rating": 1}], query,
        exact_words=True, exclude_candidate_identity=True,
    ) == wanted
    same_author = _query(author=rows[0]["author"])
    assert _score(rows[:1], same_author, exact_words=True)["score"] > wanted["score"]
    mixed = [rows[0], {**rows[1], "author": rows[0]["author"]}]
    # The shared author name can still match in the text. Opposing ratings
    # should contribute zero additional preference points.
    ratings = np.array([5.0, 1.0])
    features = RatingPreferences.from_reads(mixed, ratings)
    assert features.adjustment(same_author, ratings, 3, (0, 1), (), use_interests=True) == (0, "")
    assert any(
        "mixed ratings" in reason for reason in _score(mixed, same_author, exact_words=True)["explanation"]
    )


def test_local_title_interest_ignores_editions_and_preserves_signed_support_and_exclusion():
    rows = [
        _read(1, 5, title="Gardening Basics (Kindle Edition)"),
        _read(2, 1, title="Urban Gardening: A Novel"),
    ]
    ratings = np.array([5.0, 1.0])
    query = _query(title="Gardening Gardening", description="Unrelated words " * 500)
    features = RatingPreferences.from_reads(rows, ratings, title_interests=True)

    def points(book, excluded=()):
        return features.adjustment(book, ratings, 3, (), excluded, use_interests=True)[0]

    assert points(query) == 0
    assert 0 < points(query, (1,)) == -points(query, (0,)) < 6
    assert points(query, (1,)) == points(_query(title="Gardening"), (1,))
    assert points(_query(title="Kindle Edition"), (1,)) == points(_query(title="A Novel"), (0,)) == 0
    assert features.adjustment(query, ratings, 3, (), (1,))[0] == 0
    assert features.subset([0], ratings[:1]).adjustment(
        query, ratings[:1], 5, (), (), use_interests=True,
    )[0] == points(query, (1,))
    with pytest.raises(TypeError):
        features.title_support["gardening"] = 5


@pytest.mark.parametrize("backend", ["fastembed", "ollama", "openai-compatible", "sentence-transformers"])
def test_named_semantic_profiles_use_signed_cues_without_replacing_their_vectors(backend):
    from afterword_engine.scoring import _CachedVectorList

    rows = [_read(1, 5, "Botany", title="Wildflowers of the West", author="Eva Brooks")]
    vectors = _CachedVectorList([[1, 0]], embedding_backend=backend, embedding_model="test-vectors")
    profile = prepare_read_profile(rows, vectors, retain_full_rows=False)
    assert profile.words is None and profile.semantic_interests
    queries = [
        _query(), _query("Botany"), _query(title="Wildflowers"), _query(author="Eva Brooks"),
    ]
    plain = rank_candidates(rows, list(vectors), queries, [[0, 1]] * 4)
    scores = rank_candidates_with_profile(profile, queries, [[0, 1]] * 4)
    assert plain[0] == scores[0]
    assert scores[1]["score"] > plain[1]["score"] and "Botany" in scores[1]["explanation"][0]
    assert scores[2]["score"] > plain[2]["score"]
    assert scores[3]["score"] == plain[3]["score"] + 3
    assert rank_candidates_with_profile(
        profile, queries, [[0, 1]] * 4, rating_preferences=False,
    ) == rank_candidates(rows, list(vectors), queries, [[0, 1]] * 4, rating_preferences=False)
    # No shared text. The provider still supplies the nearest read.
    match = rank_candidates_with_profile(profile, queries[:1], [[1, 0]])[0]
    assert match["score"] > plain[0]["score"]
    assert any(rows[0]["title"] in line for line in match["explanation"])


def test_semantic_interest_never_boosts_the_closer_dislike_or_counts_the_target():
    liked = _read(1, 5, "Botany", title="Wildflowers of the North", author="Eva Brooks")
    avoided = _read(2, 1, "Snakes", title="Reptiles", author="Lara Wilder")
    query = _query("Botany", title="Wildflowers", author="Eva Brooks")
    history = [liked, avoided]
    vectors = [[1, 0, 0], [0, 1, 0]]
    nearby, contrary = [0.28, 0, 0.96], [0, 0.28, 0.96]

    def score(vector, **options):
        return rank_candidates(history, vectors, [query], [vector], **options)[0]

    assert score(contrary, semantic_interests=True) == score(contrary)
    good = score(nearby, semantic_interests=True)
    assert good["score"] > score(nearby)["score"]
    for rating in (1, 3, 5):
        target = {**query, "rating": rating}
        cached = prepare_read_profile(
            [*history, target], [*vectors, nearby], retain_full_rows=False, semantic_interests=True,
        )
        for profile in (cached, rehydrate_read_profile_rows(cached, [*history, target]), cached.subset([0, 1])):
            assert profile.semantic_interests
            assert rank_candidates_with_profile(
                profile, [query], [nearby], exclude_candidate_identity=True,
            )[0] == good
