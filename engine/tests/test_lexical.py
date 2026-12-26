"""Exact lexical ranking with the current read and candidate document formats."""

import numpy as np
import pytest
from sklearn.feature_extraction.text import CountVectorizer
from sklearn.preprocessing import normalize

from afterword_engine.embeddings import LocalHashingEmbedder
from afterword_engine.lexical import WordHistory, document, uses_local_words
from afterword_engine.ranking import rank_candidates, rank_candidates_with_profile
from afterword_engine.read_profile import prepare_read_profile, rehydrate_read_profile_rows


def test_hash_collisions_can_never_supply_a_lexical_neighbor_or_explanation():
    # The packaged local vectorizer happens to put these two distinct words
    # in the same slot. Query representations remain stable for other uses.
    embedder = LocalHashingEmbedder()
    history = [{"title": "Lighthouse", "rating": 5}]
    candidates = [{"title": "Phoenix"}, {"title": "Lighthouse Beacon"}, {"title": "Mountain"}]
    vectors = embedder._embed_numpy_sync([document(row) for row in history + candidates])
    np.testing.assert_array_equal(vectors[0], vectors[1])
    old = rank_candidates(history, vectors[:1], candidates, vectors[1:], rating_preferences=False)
    assert old[0]["score"] > old[1]["score"]
    assert any("Lighthouse" in line for line in old[0]["explanation"])
    result = rank_candidates(history, vectors[:1], candidates, vectors[1:], exact_words=True)
    assert result[0]["score"] == result[2]["score"] < result[1]["score"]
    assert result[0]["explanation"] == result[2]["explanation"] == []
    assert any("Lighthouse" in line for line in result[1]["explanation"])


def test_prepared_profile_preserves_lexical_policy_across_era_calibration_and_legacy_comparison():
    history = [{"id": 1, "title": "Lighthouse", "rating": 5}]
    candidates = [{"id": 2, "title": "Phoenix", "first_publication_year": 1998}]
    vectors = [[1.0]]
    profile = prepare_read_profile(history, vectors, exact_words=True, retain_full_rows=False)
    current = rank_candidates(history, vectors, candidates, vectors, exact_words=True)
    legacy = rank_candidates(history, vectors, candidates, vectors, rating_preferences=False)
    assert current != legacy
    # Restoring full rows for year calibration must not change the similarity method.
    assert rank_candidates(history, vectors, candidates, vectors, read_profile=profile) == current
    assert rank_candidates(history, (), candidates, vectors, read_profile=profile) == current
    assert rank_candidates_with_profile(
        rehydrate_read_profile_rows(profile, history), candidates, vectors, rating_preferences=False,
    ) == legacy


def test_first_rating_moves_a_weak_word_match_in_the_right_direction_only():
    queries = [
        {"title": "Lighthouse", "description": "Seaside village " * 120},
        {"title": "City Streets"},
    ]
    empty = rank_candidates([], [], queries, [[1], [1]], exact_words=True)
    for stars in (1, 3, 5):
        result = rank_candidates(
            [{"title": "Lighthouse", "rating": stars}], [[1]],
            queries, [[1], [1]], exact_words=True,
        )
        assert result[1] == empty[1]
        assert np.sign(result[0]["score"] - empty[0]["score"]) == np.sign(stars - 3)


def test_exact_sparse_counts_equal_full_cosines_with_novel_words_and_repetitions():
    history = [
        {"title": "A Word", "rating": 5}, {"title": "Word Word", "rating": 4},
        {"title": "Beneath the Sea", "author": "N. Blue", "rating": 1},
        {"title": "And", "author": "The", "rating": 2},
    ]
    candidates = [
        {"title": "Beneath the Sea"}, {"title": "Sea Beneath"},
        {"title": "Word", "description": "Unseen " * 500}, {"title": "New"}, {},
    ]
    texts = [document(r) for r in history + candidates]
    matrix = normalize(CountVectorizer(stop_words="english", ngram_range=(1, 2)).fit_transform(texts))
    oracle = (matrix[len(history):] @ matrix[:len(history)].T).toarray()
    words = WordHistory.from_reads(history)
    computed = words.similarities(candidates)
    np.testing.assert_allclose(computed, oracle, atol=1e-7)
    assert computed[0, 2] > computed[1, 2] > 0  # Word pairs retain their order.
    assert 0 < computed[2, 0] < 0.01
    assert np.isfinite(computed).all()
    assert not WordHistory.from_reads([{}]).similarities(candidates).any()


def test_extra_candidates_and_batch_boundaries_preserve_local_scores_and_explanations():
    history = [
        {"id": i, "title": f"Midnight Harbor {i}", "author": f"Writer {i}", "rating": 1 + i % 5}
        for i in range(1, 26)
    ]
    queries = [
        {"id": i, "title": f"Harbor Lights {i}", "author": f"Writer {i % 24 + 1}"}
        for i in range(1, 131)
    ]
    vectors = LocalHashingEmbedder()._embed_numpy_sync([document(r) for r in history + queries])
    profile = prepare_read_profile(history, vectors[:len(history)], exact_words=True)
    embedded = vectors[len(history):]
    full = rank_candidates_with_profile(profile, queries, embedded)
    # Move books on both sides of the 64-row boundaries to a short final batch.
    indices = [129, 64, 127, 0, 63, 128]
    short = rank_candidates_with_profile(profile, [queries[i] for i in indices], [embedded[i] for i in indices])
    assert len({row["score"] for row in short}) > 1
    assert short == [full[i] for i in indices]


def test_cached_lexical_history_matches_fresh_profiles_subsets_and_self_exclusion(monkeypatch):
    from afterword_engine import ranking

    monkeypatch.setattr(ranking, "_BATCH_SIZE", 1)
    history = [
        {"id": 1, "title": "Night Birds", "author": "Ann Reader", "rating": 5},
        {"id": 2, "title": "Desert Storm", "author": "Ben Reader", "rating": 1},
        {"id": 3, "title": "Summer", "author": "May Rose", "rating": 3},
        {"id": 4, "title": "Night Birds (Unabridged)", "author": "Ann Reader", "rating": 1},
    ]
    vectors = np.ones((len(history), 1))
    profile = prepare_read_profile(history, vectors, exact_words=True, retain_full_rows=False)
    assert profile.size == 3 and profile.history_rows is None
    cached = rehydrate_read_profile_rows(profile, history)
    assert cached.words is profile.words
    queries = [
        {"title": "Storm Birds", "author": "Ann Reader"},
        {"title": "Desert Storm (Unabridged)", "author": "Ben Reader"},
    ]
    q = np.ones((2, 1))
    masked = rank_candidates_with_profile(cached, queries, q, exclude_candidate_identity=True)
    subset = cached.subset([0, 2])
    direct = rank_candidates([history[0], history[2]], q, queries, q, exact_words=True)
    assert masked[1] == direct[1]
    assert rank_candidates_with_profile(subset, queries, q, publication_era=False) == direct
    assert rank_candidates_with_profile(profile, queries, q, exclude_candidate_identity=True) == masked


@pytest.mark.parametrize("backend,model", [("remote", "hashing-768"), ("local", "custom"), (None, None)])
def test_only_the_builtin_hash_provider_uses_word_similarity(backend, model):
    assert uses_local_words(LocalHashingEmbedder.name, LocalHashingEmbedder.model)
    assert not uses_local_words(backend, model)
