import numpy as np
import pytest

from afterword_engine.ranking import _read_day, normalized_vector_matrix, rank_candidates
from afterword_engine.embeddings import cosine
from identity_fixtures import (
    ALTERNATE_EDITION_FIXTURES,
    COAUTHOR_FIXTURES,
    NEIGHBORING_SERIES_INSTALLMENT_FIXTURES,
    clone_fixture,
    make_verified_and_stale_work_id_rows,
)


def book(book_id, title, author, rating=None):
    value = {"id": book_id, "title": title, "author": author}
    if rating is not None:
        value["rating"] = rating
    return value


def test_positive_neighbor_ranks_candidate_and_explains_match():
    reads = [book(1, "Loved", "Writer", 5), book(2, "Disliked", "Other", 1)]
    candidates = [book(10, "Near loved", "New"), book(11, "Near disliked", "New")]
    result = rank_candidates(reads, [[1, 0], [-1, 0]], candidates, [[1, 0], [-1, 0]])
    assert result[0]["id"] == 10
    assert result[0]["score"] > result[1]["score"]
    assert any("Loved" in text for text in result[0]["explanation"])
    assert any("Disliked" in text for text in result[1]["explanation"])


def test_empty_history_uses_54_fallback_and_three_star_is_neutral():
    candidate = book(10, "Candidate", "New")
    assert rank_candidates([], [], [candidate], [[1, 0]])[0]["score"] == 54.0
    three_star = rank_candidates([book(1, "Middle", "Writer", 3)], [[1, 0]], [candidate], [[1, 0]])
    assert three_star[0]["score"] == 54.0


def test_author_shrinkage_mixes_history_and_is_not_exact_match_bonus():
    reads = [book(1, "A", "Writer", 5), book(2, "B", "Writer", 1)]
    result = rank_candidates(reads, [[1, 0], [1, 0]], [book(10, "C", "Writer")], [[1, 0]])[0]
    assert result["score"] == 66.0
    assert any("mixed ratings" in text for text in result["explanation"])


def test_batching_and_duplicate_reads_are_deterministic():
    reads = [book(2, "Same", "Author", 5), book(1, "Same", "Author", 1)]
    candidates = [book(i, f"Candidate {i}", "New") for i in range(80)]
    vectors = [[float(i % 7), 1.0] for i in range(80)]
    first = rank_candidates(reads, [[1, 0], [1, 0]], candidates, vectors)
    second = rank_candidates(reads, [[1, 0], [1, 0]], candidates, vectors)
    assert [(x["id"], x["score"]) for x in first] == [(x["id"], x["score"]) for x in second]
    assert len(first) == 80
    single = rank_candidates([reads[1]], [[1, 0]], candidates, vectors)
    assert [r["score"] for r in first] == [r["score"] for r in single]


def test_duplicate_reads_prefer_newer_valid_read_day_before_lowest_id():
    candidate = [book(10, "Candidate", "New")]
    candidate_vectors = [[1.0, 0.0]]

    older_disliked = {**book(1, "Piranesi", "Susanna Clarke", 1), "read_at": "2021-04-01"}
    newer_loved = {
        **book(2, "Piranesi (Unabridged)", "Susanna Clarke", 5),
        "read_at": "2025/08/15",
    }
    expected_loved = rank_candidates([newer_loved], [[1.0, 0.0]], candidate, candidate_vectors)[0]["score"]
    expected_disliked = rank_candidates([older_disliked], [[1.0, 0.0]], candidate, candidate_vectors)[0]["score"]
    assert expected_loved > expected_disliked

    for ordered_reads in ([older_disliked, newer_loved], [newer_loved, older_disliked]):
        ranked = rank_candidates(ordered_reads, [[1.0, 0.0], [1.0, 0.0]], candidate, candidate_vectors)
        assert ranked[0]["score"] == expected_loved

    # Valid completion date wins over undated or invalid-date duplicate with lower id.
    undated_lower_id = {**book(1, "Piranesi", "Susanna Clarke", 1), "read_at": "not-a-date"}
    ranked_vs_undated = rank_candidates(
        [undated_lower_id, newer_loved], [[1.0, 0.0], [1.0, 0.0]], candidate, candidate_vectors
    )
    assert ranked_vs_undated[0]["score"] == expected_loved

    # Same completion day falls back to the lowest read id.
    same_day_low_id = {**book(1, "Piranesi", "Susanna Clarke", 1), "read_at": "2025-08-15"}
    same_day_high_id = {**book(2, "Piranesi", "Susanna Clarke", 5), "read_at": "2025/08/15"}
    expected_same_day = rank_candidates(
        [same_day_low_id], [[1.0, 0.0]], candidate, candidate_vectors
    )[0]["score"]
    ranked_same_day = rank_candidates(
        [same_day_high_id, same_day_low_id], [[1.0, 0.0], [1.0, 0.0]], candidate, candidate_vectors
    )
    assert ranked_same_day[0]["score"] == expected_same_day


def test_invalid_or_mismatched_vectors_fail_cleanly():
    with pytest.raises(ValueError):
        rank_candidates([book(1, "A", "A", 5)], [[1, 0]], [book(2, "B", "B")], [[1, 0, 0]])
    with pytest.raises(ValueError):
        rank_candidates([book(1, "A", "A", 5)], [[np.nan, 0]], [book(2, "B", "B")], [[1, 0]])


def test_large_finite_vectors_keep_direction_during_normalization():
    ranked = rank_candidates(
        [book(1, "Loved", "Writer", 5)],
        [[1e300, 0]],
        [book(2, "Candidate", "New")],
        [[1e300, 0]],
    )
    assert ranked[0]["score"] == 97.0
    np.testing.assert_allclose(normalized_vector_matrix([[1e300, 0]]), [[1, 0]])
    assert cosine([1e300, 0], [1e300, 0]) == 1.0


def test_scoring_normalization_rejects_nonfinite_and_ragged_vectors():
    with pytest.raises(ValueError, match="finite"):
        normalized_vector_matrix([[np.inf, 0]])
    with pytest.raises(ValueError, match="numeric rows"):
        normalized_vector_matrix([[1, 0], [1]])


def test_formula_parity_no_negative_neighbors_and_zero_vectors_stay_finite():
    reads = [book(1, "Loved", "Writer", 5)]
    result = rank_candidates(reads, np.asarray([[1.0, 0.0]]), [book(2, "Candidate", "New",)], np.asarray([[1.0, 0.0]]))[0]
    # 42 + 48*1 + 3.5*(5-3) + 0 author delta.
    assert result["score"] == 97.0
    zero = rank_candidates([], np.empty((0, 2)), [book(3, "Zero", "New")], np.asarray([[0.0, 0.0]]))[0]
    assert zero["score"] == 54.0
    assert np.isfinite(zero["score"])


def test_kernel_rating_ramps_in_for_short_history():
    reads = [book(1, "Loved", "A", 5), book(2, "Disliked", "B", 1)]
    candidates = [book(3, "Near loved", "C"), book(4, "Near disliked", "D")]
    ranked = rank_candidates(reads, [[1, 0], [0, 1]], candidates, [[1, 0], [0, 1]])
    # One effective neighbor contributes only 1/(1+5) of the old kernel term.
    assert [item["score"] for item in ranked] == [97.1, 10.9]


def test_kernel_ess5_distinguishes_one_dominant_neighbor_from_diffuse_evidence():
    dimensions = 101
    candidate_vector = np.zeros(dimensions, dtype=np.float32)
    candidate_vector[0] = 1.0
    reads = [
        book(index, f"Read {index}", f"Author {index}", 5 if index < 40 else 3)
        for index in range(100)
    ]
    dominant_vectors = []
    diffuse_vectors = []
    for index in range(40):
        dominant_similarity = 1.0 if index == 0 else 0.25
        dominant_vector = np.zeros(dimensions, dtype=np.float32)
        dominant_vector[0] = dominant_similarity
        dominant_vector[index + 1] = np.sqrt(1.0 - dominant_similarity ** 2)
        dominant_vectors.append(dominant_vector)

        diffuse_vector = np.zeros(dimensions, dtype=np.float32)
        diffuse_vector[0] = 0.5
        diffuse_vector[index + 1] = np.sqrt(0.75)
        diffuse_vectors.append(diffuse_vector)
    for index in range(60):
        vector = np.zeros(dimensions, dtype=np.float32)
        vector[41 + index] = 1.0
        dominant_vectors.append(vector)
        diffuse_vectors.append(vector)

    candidate = book(1000, "Candidate", "Unseen author")
    dominant = rank_candidates(
        reads, dominant_vectors, [candidate], [candidate_vector]
    )[0]
    diffuse = rank_candidates(
        reads, diffuse_vectors, [candidate], [candidate_vector]
    )[0]

    # Both fixtures have the same kernel rating (5), global mean (3.8),
    # local top-five rating (5), and undated recency term (zero). The dominant
    # kernel has ESS≈1; the equal-weight kernel has ESS=40.
    assert dominant["score"] == 81.0
    assert diffuse["score"] == 83.7


def test_kernel_leave_one_identity_out_matches_a_history_without_that_identity():
    reads = [
        book(1, "Target", "Target author", 5),
        book(2, "Target", "Target author", 1),  # duplicate identity is ignored
        book(3, "Neighbor A", "Author A", 5),
        book(4, "Neighbor B", "Author B", 4),
        book(5, "Neighbor C", "Author C", 2),
        book(6, "Neighbor D", "Author D", 3),
    ]
    vectors = [
        [1, 0, 0, 0],
        [1, 0, 0, 0],
        [.8, .6, 0, 0],
        [.6, 0, .8, 0],
        [.4, 0, 0, np.sqrt(.84)],
        [0, 1, 0, 0],
    ]
    candidate = book(10, "Target", "Target author")
    candidate_vector = [1, 0, 0, 0]

    excluded = rank_candidates(
        reads,
        vectors,
        [candidate],
        [candidate_vector],
        exclude_candidate_identity=True,
    )[0]
    remaining = [index for index, item in enumerate(reads) if item["title"] != "Target"]
    explicit = rank_candidates(
        [reads[index] for index in remaining],
        [vectors[index] for index in remaining],
        [candidate],
        [candidate_vector],
    )[0]

    assert excluded["score"] == explicit["score"]


def test_kernel_does_not_infer_a_rating_without_positive_similarity():
    reads = [book(i, f"Read {i}", "Writer", 5 if i < 41 else 1) for i in range(1, 42)]
    result = rank_candidates(reads, [[1, 0]] * len(reads), [book(50, "Orthogonal", "New")], [[0, 1]])
    assert result[0]["score"] == 42.0


def test_recent_ratings_receive_more_weight_without_changing_undated_history():
    reads = [book(1, "Loved", "A", 5), book(2, "Disliked", "B", 1)]
    candidate = book(3, "Candidate", "C")
    undated = rank_candidates(reads, [[1, 0], [1, 0]], [candidate], [[1, 0]])[0]["score"]
    reads[0]["read_at"], reads[1]["read_at"] = "2010/01/01", "2025/01/01"
    recent_dislike = rank_candidates(reads, [[1, 0], [1, 0]], [candidate], [[1, 0]])[0]["score"]
    reads[0]["read_at"], reads[1]["read_at"] = reads[1]["read_at"], reads[0]["read_at"]
    recent_like = rank_candidates(reads, [[1, 0], [1, 0]], [candidate], [[1, 0]])[0]["score"]
    assert recent_dislike < undated < recent_like


def test_supported_read_dates_normalize_to_utc_and_invalid_dates_are_unknown():
    assert _read_day("2026/09/22") == _read_day("2026-09-22")
    assert _read_day("Mon, 21 Sep 2026 17:00:00 -0700") == _read_day("2026-09-22")
    assert _read_day("not a date") is None


def test_sparse_catalog_metadata_shrinks_ranking_toward_neutral_and_explains_it():
    reads = [book(1, "Loved", "Writer", 5)]
    sparse = {
        **book(10, "Sparse", "New"),
        "catalog_confidence": 1.0,
        "description": "",
        "genres": "[]",
    }
    rich = {
        **book(11, "Detailed", "New"),
        "catalog_confidence": 1.0,
        "description": "A detailed description. " * 24,
        "genres": '["Fiction", "Mystery", "Historical fiction", "Family"]',
    }
    result = rank_candidates(reads, [[1, 0]], [sparse, rich], [[1, 0], [1, 0]])

    ranked = {item["id"]: item for item in result}
    assert ranked[11]["metadata_confidence"] == 1.0
    assert ranked[10]["metadata_confidence"] == 0.45
    assert ranked[10]["score"] < ranked[11]["score"]
    assert any("catalog details are sparse" in text for text in ranked[10]["explanation"])


def test_fifty_book_sparse_and_neural_catalogs_emit_zero_false_negative_neighbor_caveats():
    import asyncio
    from afterword_engine.embeddings import LocalHashingEmbedder
    from afterword_engine.scoring import document

    genres_liked = [
        ["Science fiction", "Space opera"],
        ["Literary fiction", "History"],
        ["Mystery", "Detective"],
    ]
    reads = []
    for idx in range(1, 16):
        g = genres_liked[idx % len(genres_liked)]
        reads.append(
            {
                "id": idx,
                "title": f"Beloved Chronicle {idx}",
                "author": f"Favorite Writer {idx}",
                "rating": 5 if idx % 2 else 4,
                "genres": g,
                "description": f"An imaginative novel about exploration, memory, and discovery in {g[0].lower()}.",
            }
        )
    for idx in range(16, 21):
        reads.append(
            {
                "id": idx,
                "title": f"Unpleasant Tome {idx}",
                "author": f"Disliked Writer {idx}",
                "rating": 1 if idx % 2 else 2,
                "genres": ["Business", "Corporate strategy"],
                "description": "A repetitive manual on quarterly enterprise procurement workflows and spreadsheets.",
            }
        )

    candidates = []
    for idx in range(1, 51):
        g = genres_liked[idx % len(genres_liked)]
        candidates.append(
            {
                "id": 100 + idx,
                "title": f"Promising Novel {idx}",
                "author": f"New Voice {idx}",
                "genres": g,
                "description": f"A compelling story of human connection, mystery, and discovery across {g[0].lower()} worlds.",
                "source_name": "Curated Shelf",
            }
        )

    # 1. Sparse 768-dim local hashing catalog over scoring.document()
    embedder = LocalHashingEmbedder()
    read_vecs_sparse = asyncio.run(embedder.embed([document(r) for r in reads]))
    cand_vecs_sparse = asyncio.run(embedder.embed([document(c) for c in candidates]))
    sparse_ranked = rank_candidates(reads, read_vecs_sparse, candidates, cand_vecs_sparse)
    sparse_net_positive = [item for item in sparse_ranked if item["score"] >= 50.0]
    assert len(sparse_net_positive) == 50
    assert sum(
        any("similar to a 1–2★ book" in line for line in item["explanation"])
        for item in sparse_net_positive
    ) == 0

    # 2. Dense 384-dim neural catalog (anisotropic shared-domain cosine floor ~0.35)
    rng = np.random.default_rng(42)
    shared_bg = rng.normal(0.0, 1.0, 384)
    shared_bg /= np.linalg.norm(shared_bg)
    liked_topic = rng.normal(0.0, 1.0, 384)
    liked_topic /= np.linalg.norm(liked_topic)
    disliked_topic = rng.normal(0.0, 1.0, 384)
    disliked_topic /= np.linalg.norm(disliked_topic)

    read_vecs_dense = []
    for r in reads:
        topic = liked_topic if r["rating"] >= 4 else disliked_topic
        vec = 0.58 * shared_bg + 0.55 * topic + 0.60 * rng.normal(0.0, 1.0 / np.sqrt(384), 384)
        read_vecs_dense.append(vec / np.linalg.norm(vec))

    cand_vecs_dense = []
    for _ in candidates:
        vec = 0.58 * shared_bg + 0.55 * liked_topic + 0.60 * rng.normal(0.0, 1.0 / np.sqrt(384), 384)
        cand_vecs_dense.append(vec / np.linalg.norm(vec))

    dense_ranked = rank_candidates(reads, read_vecs_dense, candidates, cand_vecs_dense)
    dense_net_positive = [item for item in dense_ranked if item["score"] >= 50.0]
    assert len(dense_net_positive) == 50
    assert sum(
        any("similar to a 1–2★ book" in line for line in item["explanation"])
        for item in dense_net_positive
    ) == 0

    # True disliked neighbor still emits the caveat
    disliked_clone_vec = 0.58 * shared_bg + 0.85 * disliked_topic
    disliked_clone_vec /= np.linalg.norm(disliked_clone_vec)
    disliked_result = rank_candidates(
        reads,
        read_vecs_dense,
        [{"id": 999, "title": "Enterprise Spreadsheet Sequel", "author": "Other"}],
        [disliked_clone_vec],
    )[0]
    assert any("Reduced: similar to a 1–2★ book" in line for line in disliked_result["explanation"])


def test_author_penalty_explains_prior_low_ratings_and_orders_positives_source_caveats():
    reads = [
        book(1, "Loved Classic", "Great Author", 5),
        book(2, "Disappointing One", "Weak Author", 1),
        book(3, "Disappointing Two", "Weak Author", 2),
        book(4, "Solo Miss", "Single Miss Author", 2),
    ]
    read_vectors = [[1, 0], [0, 1], [0, 1], [0, 1]]
    candidates = [
        {
            **book(10, "Another Try", "Weak Author"),
            "source_name": "Indie Feed",
            "catalog_confidence": 1.0,
            "description": "",
            "genres": "[]",
        },
        book(11, "Second Book", "Single Miss Author"),
    ]
    ranked = {
        item["id"]: item
        for item in rank_candidates(reads, read_vectors, candidates, [[1, 0], [1, 0]])
    }
    explanations = ranked[10]["explanation"]
    assert "Closest highly rated title: Loved Classic" in explanations
    assert "From Indie Feed" in explanations
    assert "Reduced: you rated books by this author poorly" in explanations
    assert any("catalog details are sparse" in line for line in explanations)

    pos_idx = explanations.index("Closest highly rated title: Loved Classic")
    source_idx = explanations.index("From Indie Feed")
    author_caveat_idx = explanations.index("Reduced: you rated books by this author poorly")
    sparse_caveat_idx = next(
        idx for idx, line in enumerate(explanations) if "catalog details are sparse" in line
    )
    assert pos_idx < source_idx < author_caveat_idx
    assert source_idx < sparse_caveat_idx

    assert "Reduced: you rated a book by this author poorly" in ranked[11]["explanation"]


def test_normalize_explanation_items_preserves_author_particles_and_prefixes_without_title_mangling():
    from afterword_engine.ranking import normalize_explanation_items

    # Matching candidate author restores exact catalog casing (including particles, prefixes, initials).
    assert normalize_explanation_items(
        [
            "Raised using books you saved, imported, or positively rated (author melissa de la cruz)",
        ],
        author="Melissa de la Cruz",
    ) == [
        "Raised using books you shortlisted, added to Librarr, or rated highly (author Melissa de la Cruz)"
    ]
    assert normalize_explanation_items(
        [
            "Raised using books you saved, imported, or positively rated (author ian mcdonald)",
        ],
        author="Ian McDonald",
    ) == [
        "Raised using books you shortlisted, added to Librarr, or rated highly (author Ian McDonald)"
    ]

    # Without a matching candidate author, raw author tokens are never mangled via .title().
    unmatched = normalize_explanation_items(
        [
            "Raised using books you shortlisted, added to Librarr, or rated highly (author de la cruz, author mcdonald)",
        ]
    )
    assert unmatched == [
        "Raised using books you shortlisted, added to Librarr, or rated highly (author de la cruz, author mcdonald)"
    ]
    assert "De La Cruz" not in unmatched[0]
    assert "Mcdonald" not in unmatched[0]


def test_format_recommendation_item_normalizes_legacy_explanations():
    from afterword_engine.main import _format_recommendation_item

    formatted = _format_recommendation_item(
        {
            "id": 91,
            "title": "River of Gods",
            "author": "Ian McDonald",
            "genres": '["Sci-Fi & Fantasy"]',
            "release_date": "2004-03-01",
            "explanation": '["Raised using books you saved, imported, or positively rated (author ian mcdonald, subject sci fi fantasy)", "Lowered slightly after appearing on several recent days without a decision"]',
            "cover_url": "",
            "source_url": "",
        },
        format_urls=False,
    )
    assert formatted["genres"] == ["Sci-Fi & Fantasy"]
    assert formatted["explanation"] == [
        "Raised using books you shortlisted, added to Librarr, or rated highly (author Ian McDonald, subject Sci-Fi & Fantasy)",
        "Lowered after appearing on several recent days without a decision",
    ]


def test_rank_candidates_indexes_additional_authors_and_deduplicates_shared_reads():
    reads = [
        {
            **book(1, "This Is How You Lose the Time War", "Amal El-Mohtar", rating=5),
            "additional_authors": "Max Gladstone",
        },
        book(2, "Baseline Book A", "Neutral Writer A", rating=3),
        book(3, "Baseline Book B", "Neutral Writer B", rating=3),
    ]
    read_vectors = [[1.0, 0.0], [0.0, 1.0], [0.0, 1.0]]
    candidates = [
        book(10, "Solo Amal Novel", "Amal El-Mohtar"),
        book(11, "Solo Max Novel", "Max Gladstone (Goodreads Author)"),
        book(12, "Second Time Collaboration", "Amal El-Mohtar & Max Gladstone"),
        book(13, "Unrelated Novel", "Someone Else"),
    ]
    candidate_vectors = [[0.6, 0.8]] * len(candidates)

    ranked = {
        item["id"]: item
        for item in rank_candidates(reads, read_vectors, candidates, candidate_vectors)
    }

    assert ranked[10]["score"] > ranked[13]["score"]
    # Solo primary, role-tagged secondary, and co-authored candidates receive the exact same
    # single-read author_delta without double counting the shared collaboration.
    assert ranked[10]["score"] == ranked[11]["score"] == ranked[12]["score"]
    for cid in (10, 11, 12):
        assert "You rated a book by this author highly" in ranked[cid]["explanation"]


def test_rank_candidates_never_treats_placeholder_or_empty_authors_as_shared_contributor():
    reads = [
        book(1, "Anonymous Anthology", "Various", rating=5),
        book(2, "Orphaned Import", "Unknown author", rating=1),
        book(3, "Blank Author Read", "", rating=5),
        book(4, "Anchor Read", "Real Author", rating=3),
    ]
    read_vectors = [[0.0, 1.0]] * len(reads)
    candidates = [
        book(10, "Candidate Various", "Various"),
        book(11, "Candidate Unknown", "Unknown author"),
        book(12, "Candidate Blank", ""),
        book(13, "Candidate Fresh", "Unseen Writer"),
    ]
    candidate_vectors = [[1.0, 0.0]] * len(candidates)

    ranked = {
        item["id"]: item
        for item in rank_candidates(reads, read_vectors, candidates, candidate_vectors)
    }

    assert (
        ranked[10]["score"]
        == ranked[11]["score"]
        == ranked[12]["score"]
        == ranked[13]["score"]
    )
    for cid in (10, 11, 12):
        joined = " ".join(ranked[cid]["explanation"])
        assert "by this author" not in joined
        assert "mixed ratings" not in joined


def test_normalize_explanation_items_names_clean_coauthor_and_preserves_section_order():
    from afterword_engine.ranking import normalize_explanation_items

    normalized = normalize_explanation_items(
        [
            "Reduced: catalog details are sparse",
            "Moved up for variety so one author does not crowd your top picks",
            "From Locus Magazine",
            "Raised using books you shortlisted, added to Librarr, or rated highly (author terry pratchett)",
            "Closest highly rated title: Going Postal",
        ],
        author="Neil Gaiman (Goodreads Author) & Terry Pratchett (Goodreads Author)",
    )
    assert normalized == [
        "Raised using books you shortlisted, added to Librarr, or rated highly (author Terry Pratchett)",
        "Closest highly rated title: Going Postal",
        "From Locus Magazine",
        "Moved up for variety so one author does not crowd your top picks",
        "Reduced: catalog details are sparse",
    ]


def test_rank_candidates_retains_separate_ratings_for_numbered_series_volumes():
    numbered = NEIGHBORING_SERIES_INSTALLMENT_FIXTURES["numbered_volumes"]
    reads = [
        clone_fixture(numbered["heartstopper_v1_candidate"], id=1),
        clone_fixture(numbered["heartstopper_v2"], id=2),
        clone_fixture(numbered["expanse_v3"], id=3),
    ]
    read_vectors = [
        [1.0, 0.0, 0.0],
        [0.0, 1.0, 0.0],
        [0.0, 0.0, 1.0],
    ]
    candidates = [
        book(10, "Warm Graphic Romance", "Another Author"),
    ]
    ranked = rank_candidates(reads, read_vectors, candidates, [[0.0, 1.0, 0.0]])[0]
    assert ranked["score"] > 50.0
    assert any("Heartstopper (Heartstopper, #2)" in line for line in ranked["explanation"])


def test_format_recommendation_item_emits_series_label_and_strips_raw_series_tags():
    from afterword_engine.main import _format_recommendation_item

    formatted = _format_recommendation_item(
        {
            "id": 92,
            "title": "Hell Bent",
            "author": "Leigh Bardugo",
            "genres": '["Fantasy", "series:alex_stern", "Dark Academia"]',
            "release_date": "2023-01-10",
            "explanation": "[]",
            "cover_url": "",
            "source_url": "",
        },
        format_urls=False,
    )
    assert formatted["genres"] == ["Fantasy", "Dark Academia"]
    assert formatted["series_label"] == "Alex Stern"


def test_read_profile_immutability_and_normalized_vector_matrix_preserves_inputs():
    from afterword_engine.read_profile import ReadProfile, prepare_read_profile

    raw_input = np.array([[3.0, 4.0], [-5.0, 12.0]], dtype=np.float64)
    snapshot = raw_input.copy()
    normed = normalized_vector_matrix(raw_input)
    np.testing.assert_array_equal(raw_input, snapshot)
    assert normed.dtype == np.float32

    reads = [
        {**book(2, "Loved Book", "Author A", 5), "read_at": "2025-03-10"},
        {**book(1, "Disliked Book", "Author B", 1), "read_at": "2024-01-05"},
        {**book(3, "Neutral Book", "Author A", 3), "read_at": None},
    ]
    read_vectors = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
    profile = prepare_read_profile(reads, read_vectors, retain_full_rows=False)
    assert isinstance(profile, ReadProfile)
    assert len(profile) == 3
    assert profile.history_rows is None
    assert list(profile.non_negative_history_indices) == [1, 2]

    for field_name in (
        "all_matrix",
        "pos_matrix",
        "neg_matrix",
        "rating_values",
        "read_ordinals",
        "positive_history_indices",
        "negative_history_indices",
        "non_negative_history_indices",
        "positive_column_by_history_index",
        "negative_column_by_history_index",
    ):
        arr = getattr(profile, field_name)
        assert arr.flags.writeable is False, field_name
        if len(arr):
            with pytest.raises(ValueError):
                arr[0] = 0

    with pytest.raises(TypeError):
        profile.history_index_by_identity["extra"] = 99  # type: ignore[index]
    with pytest.raises(TypeError):
        profile.author_history_indices["extra"] = (99,)  # type: ignore[index]


def test_forty_neighbor_cutoff_ties_and_signed_zeros_preserve_read_id_order():
    from afterword_engine.read_profile import prepare_read_profile

    # 35 strict top neighbors (similarity ~0.6) + 20 tied neighbors at the 40-neighbor
    # cutoff (similarity ~0.55): keep pos_matrix, neg_matrix, and global_mean identical
    # while swapping which tied books have the lowest read IDs (100..104 vs 115..119).
    base_reads = [
        {**book(idx, f"Strong {idx}", f"Author {idx}", 4), "read_at": f"2024-01-{(idx % 28) + 1:02d}"}
        for idx in range(1, 36)
    ]
    base_vecs = [[0.6, 0.8, 0.0] for _ in range(35)]
    tied_vec = [0.55, float(np.sqrt(1.0 - 0.55**2)), 0.0]

    high_early_reads = list(base_reads)
    low_early_reads = list(base_reads)
    all_vecs = list(base_vecs) + [tied_vec for _ in range(20)]
    for offset in range(20):
        read_id = 100 + offset
        high_early_reads.append(
            {
                **book(read_id, f"Tied {offset}", f"Tied Author {offset}", 5 if offset < 10 else 1),
                "read_at": "2025-06-01" if offset < 10 else "2018-01-01",
            }
        )
        low_early_reads.append(
            {
                **book(read_id, f"Tied {offset}", f"Tied Author {offset}", 1 if offset < 10 else 5),
                "read_at": "2018-01-01" if offset < 10 else "2025-06-01",
            }
        )

    rng = np.random.default_rng(77)
    perm = rng.permutation(len(all_vecs))
    shuffled_high = [high_early_reads[int(i)] for i in perm]
    shuffled_low = [low_early_reads[int(i)] for i in perm]
    shuffled_vecs = [all_vecs[int(i)] for i in perm]

    candidate = [book(999, "Query", "Unseen Author")]
    query_vec = [[1.0, 0.0, 0.0]]

    ranked_high = rank_candidates(
        shuffled_high, shuffled_vecs, candidate, query_vec, publication_era=False
    )[0]
    ranked_low = rank_candidates(
        shuffled_low, shuffled_vecs, candidate, query_vec, publication_era=False
    )[0]
    assert ranked_high["score"] > ranked_low["score"]

    profile_high = prepare_read_profile(shuffled_high, shuffled_vecs)
    cand_norm = normalized_vector_matrix(query_vec, profile_high.dimensions)
    sims = (cand_norm @ profile_high.all_matrix.T)[0]
    ref_neighbors = np.argsort(-sims, kind="stable")[:40]
    assert list(ref_neighbors) == list(range(40))
    ranked_with_profile = rank_candidates(
        (), (), candidate, query_vec, publication_era=False, read_profile=profile_high
    )[0]
    assert ranked_high == ranked_with_profile

    # Verify -0.0 and +0.0 similarities at the 40-neighbor cutoff preserve read-ID order.
    from afterword_engine.ranking import _select_top_neighbors

    signed_zero_row = np.array(
        [1.0] + [-0.0 if idx % 2 == 0 else 0.0 for idx in range(1, 55)],
        dtype=np.float32,
    )
    assert any(np.signbit(val) and val == 0.0 for val in signed_zero_row[1:])
    assert any((not np.signbit(val)) and val == 0.0 for val in signed_zero_row[1:])
    expected_ref_order = np.argsort(-signed_zero_row, kind="stable")[:40]
    got_neighbors = _select_top_neighbors(signed_zero_row, 40, unmasked=True)
    np.testing.assert_array_equal(got_neighbors, expected_ref_order)
    assert list(got_neighbors) == list(range(40))

    # Also check masked (-np.inf) leave-one-out with -0.0 and +0.0 cutoff ties.
    masked_zero_row = signed_zero_row.copy()
    masked_zero_row[5] = -np.inf
    got_masked_neighbors = _select_top_neighbors(masked_zero_row, 40, unmasked=False)
    expected_masked = [i for i in range(41) if i != 5]
    assert list(got_masked_neighbors) == expected_masked

    zero_tie_reads = [{**book(1, "Anchor", "Anchor Author", 4), "read_at": "2025-01-01"}]
    zero_tie_vecs = [[1.0, 0.0, 0.0]]
    for idx in range(2, 52):
        rating = 5 if idx <= 40 else 1
        zero_tie_reads.append(
            {
                **book(idx, f"Orthogonal {idx}", f"Ortho Author {idx}", rating),
                "read_at": "2020-01-01" if idx <= 40 else "2025-06-01",
            }
        )
        zero_tie_vecs.append([-0.0 if idx % 2 == 0 else 0.0, 1.0, 0.0])

    zero_profile = prepare_read_profile(zero_tie_reads, zero_tie_vecs)
    got_zero = rank_candidates(
        zero_tie_reads, zero_tie_vecs, candidate, [[1.0, 0.0, 0.0]], publication_era=False
    )[0]
    got_zero_profile = rank_candidates(
        (), (), candidate, [[1.0, 0.0, 0.0]], publication_era=False, read_profile=zero_profile
    )[0]
    assert got_zero == got_zero_profile


def test_read_profile_edge_cases_and_leave_one_out_parity():
    from afterword_engine.read_profile import prepare_read_profile

    # 1. Empty history with ReadProfile
    empty_profile = prepare_read_profile([], np.empty((0, 3)))
    cand = [book(10, "Solo Candidate", "New Author")]
    assert (
        rank_candidates([], [], cand, [[1.0, 0.0, 0.0]])
        == rank_candidates((), (), cand, [[1.0, 0.0, 0.0]], read_profile=empty_profile)
    )

    # 2. Single-read leave-one-out exclusion (n_eff == 0 -> neutral 54.0 fallback)
    single_read = [book(1, "Only Read", "Solo Writer", 5)]
    single_vec = [[1.0, 0.0, 0.0]]
    single_profile = prepare_read_profile(single_read, single_vec, retain_full_rows=False)
    loo_single = rank_candidates(
        single_read,
        (),
        [book(99, "Only Read", "Solo Writer")],
        [[1.0, 0.0, 0.0]],
        exclude_candidate_identity=True,
        read_profile=single_profile,
    )[0]
    assert loo_single["score"] == 54.0
    assert loo_single["explanation"] == []

    # 3. All-neutral 3-star profile and all-negative 1-2 star profile (with leave-one-out)
    neutral_reads = [book(i, f"Neutral {i}", f"Writer {i}", 3) for i in range(1, 5)]
    neutral_vecs = [[1.0, float(i), 0.5] for i in range(1, 5)]
    neutral_profile = prepare_read_profile(neutral_reads, neutral_vecs, retain_full_rows=False)
    neutral_cands = [book(10 + i, f"Neutral {i}", f"Writer {i}") for i in range(1, 5)]
    for i, item in enumerate(
        rank_candidates(
            neutral_reads,
            (),
            neutral_cands,
            neutral_vecs,
            exclude_candidate_identity=True,
            read_profile=neutral_profile,
        )
    ):
        rem_reads = neutral_reads[:i] + neutral_reads[i + 1 :]
        rem_vecs = neutral_vecs[:i] + neutral_vecs[i + 1 :]
        expected = rank_candidates(rem_reads, rem_vecs, [neutral_cands[i]], [neutral_vecs[i]])[0]
        assert item == expected

    negative_reads = [book(i, f"Bad {i}", f"Writer {i % 2}", 1 if i % 2 else 2) for i in range(1, 5)]
    negative_vecs = [[1.0, 0.2 * i, 0.1] for i in range(1, 5)]
    negative_profile = prepare_read_profile(negative_reads, negative_vecs, retain_full_rows=False)
    negative_cands = [book(20 + i, f"Bad {i}", f"Writer {i % 2}") for i in range(1, 5)]
    for i, item in enumerate(
        rank_candidates(
            negative_reads,
            (),
            negative_cands,
            negative_vecs,
            exclude_candidate_identity=True,
            read_profile=negative_profile,
        )
    ):
        rem_reads = negative_reads[:i] + negative_reads[i + 1 :]
        rem_vecs = negative_vecs[:i] + negative_vecs[i + 1 :]
        expected = rank_candidates(rem_reads, rem_vecs, [negative_cands[i]], [negative_vecs[i]])[0]
        assert item == expected

    # 4. 1-to-6 positive counts under leave-one-out exclusion (exercising pos_eff 0..5)
    for pos_count in range(1, 7):
        pos_reads = [
            book(i, f"Liked {i}", f"Author {i}", 5 if i % 2 else 4)
            for i in range(1, pos_count + 1)
        ] + [book(100, "Disliked", "Other Author", 1)]
        pos_vecs = [
            [1.0, 0.15 * i, -0.1 * (i % 3)] for i in range(1, pos_count + 1)
        ] + [[-0.5, 0.8, 0.2]]
        pos_profile = prepare_read_profile(pos_reads, pos_vecs, retain_full_rows=False)
        query_cands = [book(200 + i, r["title"], r["author"]) for i, r in enumerate(pos_reads)]
        got_all = rank_candidates(
            pos_reads,
            (),
            query_cands,
            pos_vecs,
            exclude_candidate_identity=True,
            read_profile=pos_profile,
        )
        for i, got in enumerate(got_all):
            rem_reads = pos_reads[:i] + pos_reads[i + 1 :]
            rem_vecs = pos_vecs[:i] + pos_vecs[i + 1 :]
            expected = rank_candidates(
                rem_reads, rem_vecs, [query_cands[i]], [pos_vecs[i]], publication_era=False
            )[0]
            assert got == expected


def test_shared_read_profile_is_thread_safe_across_concurrent_leave_one_out_calls():
    from concurrent.futures import ThreadPoolExecutor
    from afterword_engine.read_profile import prepare_read_profile

    rng = np.random.default_rng(2026)
    reads = [
        {
            "id": idx + 1,
            "title": f"Concurrent Read {idx + 1}",
            "author": f"Author {(idx % 12) + 1}",
            "rating": float((idx % 5) + 1),
            "read_at": f"2024-{(idx % 12) + 1:02d}-{(idx % 28) + 1:02d}",
        }
        for idx in range(90)
    ]
    read_vecs = rng.normal(size=(90, 16)).astype(np.float32)
    shared_profile = prepare_read_profile(reads, read_vecs, retain_full_rows=False)
    candidates = [
        {"id": 500 + idx, "title": r["title"], "author": r["author"], "source_name": "Shelf"}
        for idx, r in enumerate(reads)
    ]

    expected = rank_candidates(
        reads, read_vecs, candidates, read_vecs, exclude_candidate_identity=True
    )

    def worker(slice_idx: int):
        sub_cands = candidates[slice_idx::3]
        sub_vecs = read_vecs[slice_idx::3]
        return slice_idx, rank_candidates(
            reads,
            (),
            sub_cands,
            sub_vecs,
            exclude_candidate_identity=True,
            read_profile=shared_profile,
        )

    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(worker, idx % 3) for idx in range(24)]
        for fut in futures:
            slice_idx, batch_out = fut.result()
            assert batch_out == expected[slice_idx::3]


def test_publication_era_reuses_read_profile_subsets_and_falls_back_for_external_callback_rows(
    monkeypatch,
):
    from datetime import date, timedelta
    import afterword_engine.publication_era_signal as era_mod
    from afterword_engine.read_profile import ReadProfile, prepare_read_profile

    rng = np.random.default_rng(4021)
    years = list(range(1920, 2021, 5))
    reads = []
    vectors = []
    for index in range(128):
        category = (index * 7) % 10
        year = years[(index * 13) % len(years)]
        quality = 2.2 + 0.2 * category
        era_residual = 0.8 if year <= 1950 or year >= 1990 else -0.8
        reads.append(
            {
                "id": index + 1,
                "title": f"Era Read {index}",
                "author": f"Era Author {index % 32}",
                "rating": min(5.0, max(1.0, quality + era_residual)),
                "read_at": (date(2022, 1, 1) + timedelta(days=index)).isoformat(),
                "first_publication_year": year,
            }
        )
        vec = np.zeros(10, dtype=np.float64)
        vec[category] = 1.0
        vec += rng.normal(0.0, 0.07, size=10)
        vec /= np.linalg.norm(vec)
        vectors.append(vec.tolist())

    candidates = [
        {"id": 901, "title": "Early Era Candidate", "author": "New A", "first_publication_year": 1935},
        {"id": 902, "title": "Mid Era Candidate", "author": "New B", "first_publication_year": 1975},
    ]
    cand_vecs = [vectors[0], vectors[1]]

    subset_calls = 0
    real_subset = ReadProfile.subset

    def counting_subset(self, indices, *, retain_full_rows=False):
        nonlocal subset_calls
        subset_calls += 1
        return real_subset(self, indices, retain_full_rows=retain_full_rows)

    monkeypatch.setattr(ReadProfile, "subset", counting_subset)

    direct = rank_candidates(reads, vectors, candidates, cand_vecs)
    assert subset_calls == 4  # 1 seed snapshot + 3 expanding chronological folds
    assert direct[0]["publication_era"]["status"] == "activated"

    # Rehydrating from a cached retain_full_rows=False profile produces identical results.
    slim_profile = prepare_read_profile(reads, vectors, retain_full_rows=False)
    from_slim = rank_candidates(reads, (), candidates, cand_vecs, read_profile=slim_profile)
    assert from_slim == direct

    # If a custom fit_publication_era_signal test callback passes external rows/vectors to
    # baseline_score, baseline_score falls back cleanly to full rank_candidates.
    real_fit = era_mod.fit_publication_era_signal
    fallback_scores = []

    def custom_fit(rated_rows, row_vectors, baseline_score, *, max_rows=era_mod.MAX_CALIBRATION_ROWS):
        ext_rows = [
            {"id": 1, "title": "External A", "author": "Ext 1", "rating": 5, "read_at": "2020-01-01"},
            {"id": 2, "title": "External B", "author": "Ext 2", "rating": 1, "read_at": "2020-01-02"},
        ]
        ext_vecs = [np.ones(10, dtype=np.float32), -np.ones(10, dtype=np.float32)]
        query_rows = [{"id": 99, "title": "External Query", "author": "Ext 3"}]
        query_vecs = [np.ones(10, dtype=np.float32)]
        fallback_scores.extend(baseline_score(ext_rows, ext_vecs, query_rows, query_vecs))
        return real_fit(rated_rows, row_vectors, baseline_score, max_rows=max_rows)

    monkeypatch.setattr(era_mod, "fit_publication_era_signal", custom_fit)
    subset_calls = 0
    with_fallback = rank_candidates(reads, vectors, candidates, cand_vecs)
    assert len(fallback_scores) == 1
    expected_ext = rank_candidates(
        [
            {"id": 1, "title": "External A", "author": "Ext 1", "rating": 5, "read_at": "2020-01-01"},
            {"id": 2, "title": "External B", "author": "Ext 2", "rating": 1, "read_at": "2020-01-02"},
        ],
        [np.ones(10, dtype=np.float32), -np.ones(10, dtype=np.float32)],
        [{"id": 99, "title": "External Query", "author": "Ext 3"}],
        [np.ones(10, dtype=np.float32)],
        exclude_candidate_identity=True,
        publication_era=False,
    )[0]["score"]
    assert fallback_scores == [expected_ext]
    assert subset_calls == 4
    assert with_fallback == direct


def test_duplicate_and_variant_reads_keep_most_recent_rated_entry_and_keep_sequels_distinct():
    time_war = COAUTHOR_FIXTURES["time_war"]
    piranesi = ALTERNATE_EDITION_FIXTURES["piranesi"]
    dune_family = NEIGHBORING_SERIES_INSTALLMENT_FIXTURES["prefix_sequels_and_omnibuses"]
    dark_tower = NEIGHBORING_SERIES_INSTALLMENT_FIXTURES["article_subtitled"]

    older_paperback = clone_fixture(time_war["structured_read"], id=1)
    newer_subtitled = clone_fixture(time_war["subtitled_ampersand_edition"], id=2)
    candidate = book(10, "Near Time War", "Another Author")
    with_variants = rank_candidates(
        [older_paperback, newer_subtitled],
        [[1.0, 0.0], [1.0, 0.0]],
        [candidate],
        [[1.0, 0.0]],
    )
    only_latest = rank_candidates(
        [newer_subtitled],
        [[1.0, 0.0]],
        [candidate],
        [[1.0, 0.0]],
    )
    assert with_variants[0]["score"] == only_latest[0]["score"]
    assert with_variants[0]["score"] > 90.0

    newer_lower_id = clone_fixture(piranesi["base"], id=5)
    older_higher_id = clone_fixture(piranesi["unabridged_audio"], id=9)
    chronological = rank_candidates(
        [newer_lower_id, older_higher_id],
        [[1.0, 0.0], [1.0, 0.0]],
        [candidate],
        [[1.0, 0.0]],
    )
    expected_latest = rank_candidates(
        [newer_lower_id],
        [[1.0, 0.0]],
        [candidate],
        [[1.0, 0.0]],
    )
    assert chronological[0]["score"] == expected_latest[0]["score"]

    neighbor = {
        "id": 3,
        "title": "Independent Neighbor",
        "author": "Third Author",
        "rating": 3,
        "read_at": "2025-01-01",
    }
    comma_variant_candidate = clone_fixture(
        time_war["comma_unabridged_edition"],
        id=-1,
        title=time_war["structured_read"]["title"],
    )
    loo_variant = rank_candidates(
        [newer_subtitled, neighbor],
        [[1.0, 0.0], [0.0, 1.0]],
        [comma_variant_candidate],
        [[1.0, 0.0]],
        exclude_candidate_identity=True,
    )
    loo_explicit = rank_candidates(
        [neighbor],
        [[0.0, 1.0]],
        [comma_variant_candidate],
        [[1.0, 0.0]],
    )
    assert loo_variant[0]["score"] == loo_explicit[0]["score"]

    distinct_reads = [
        clone_fixture(dune_family["dune"], id=1),
        clone_fixture(dune_family["dune_messiah"], id=2),
        clone_fixture(dune_family["dune_omnibus"], id=3),
        clone_fixture(dark_tower["book_one"], id=4),
        clone_fixture(dark_tower["book_two"], id=5),
        clone_fixture(time_war["structured_read"], id=6, rating=5),
        clone_fixture(time_war["solo_stage_adaptation"], id=7, rating=1),
    ]
    ranked_distinct = rank_candidates(
        distinct_reads,
        [[1.0, 0.0]] * len(distinct_reads),
        [{"id": 99, "title": "New Sci-Fi", "author": "Frank Herbert"}],
        [[1.0, 0.0]],
    )[0]
    assert any("mixed ratings" in reason for reason in ranked_distinct["explanation"])


def test_verified_vs_stale_work_id_projection_deduplicates_ranking_without_collapsing_stale_ids():
    from afterword_engine.ingestion import read_identity_rows_with_current_verified_work_ids

    work_fixtures = make_verified_and_stale_work_id_rows()
    dispossessed_distinct_read = {
        "id": 104,
        "title": "The Dispossessed",
        "author": "Ursula K. Le Guin",
        "openlibrary_work_id": work_fixtures["read_metadata_rows"][1]["verified_work_id"],
        "rating": 5.0,
        "read_at": "2024-01-10",
    }
    projected_reads = read_identity_rows_with_current_verified_work_ids(
        [
            work_fixtures["verified_read"],
            work_fixtures["verified_read_newer_edition"],
            work_fixtures["stale_read_current"],
            dispossessed_distinct_read,
        ],
        work_fixtures["read_metadata_rows"],
    )

    solenoid_neighbor = book(10, "Maximalist European Fiction", "Another Author")
    with_both_solenoid = rank_candidates(
        projected_reads[:2],
        [[1.0, 0.0], [1.0, 0.0]],
        [solenoid_neighbor],
        [[1.0, 0.0]],
    )[0]
    only_newer_solenoid = rank_candidates(
        [projected_reads[1]],
        [[1.0, 0.0]],
        [solenoid_neighbor],
        [[1.0, 0.0]],
    )[0]
    assert with_both_solenoid["score"] == only_newer_solenoid["score"]
    assert with_both_solenoid["score"] > 90.0

    leguin_candidate = book(11, "Hainish Novel", "Ursula K. Le Guin")
    ranked_leguin = rank_candidates(
        projected_reads[2:],
        [[1.0, 0.0], [1.0, 0.0]],
        [leguin_candidate],
        [[1.0, 0.0]],
    )[0]
    assert any("mixed ratings" in line for line in ranked_leguin["explanation"])

    loo_verified = rank_candidates(
        [projected_reads[0], dispossessed_distinct_read],
        [[1.0, 0.0], [0.0, 1.0]],
        [work_fixtures["matching_decoupled_candidate"]],
        [[1.0, 0.0]],
        exclude_candidate_identity=True,
    )[0]
    loo_verified_explicit = rank_candidates(
        [dispossessed_distinct_read],
        [[0.0, 1.0]],
        [work_fixtures["matching_decoupled_candidate"]],
        [[1.0, 0.0]],
    )[0]
    assert loo_verified["score"] == loo_verified_explicit["score"]


def test_contributor_key_compatibility_with_variant_deduplication_and_multi_exclusion():
    from afterword_engine.ranking import rank_candidates_with_profile
    from afterword_engine.read_profile import prepare_read_profile

    good_omens = COAUTHOR_FIXTURES["good_omens"]
    older_structured = clone_fixture(
        good_omens["structured_read"],
        id=1,
        rating=2.0,
        read_at="2024-03-01",
    )
    newer_subtitled_role_annotated = {
        "id": 2,
        "title": "Good Omens (Unabridged)",
        "author": "Neil Gaiman (Goodreads Author) & Terry Pratchett (Author)",
        "rating": 5.0,
        "read_at": "2025-09-15",
    }
    baseline = book(3, "Neutral Anchor", "Baseline Author", rating=3.0)

    candidates = [
        book(10, "Going Postal", "Terry Pratchett (Goodreads Author)"),
        book(11, "Neverwhere", "Neil Gaiman"),
        book(12, "Another Collaboration", "Terry Pratchett & Neil Gaiman"),
    ]
    cand_vecs = [[0.6, 0.8]] * len(candidates)

    with_variant_duplicates = rank_candidates(
        [older_structured, newer_subtitled_role_annotated, baseline],
        [[1.0, 0.0], [1.0, 0.0], [0.0, 1.0]],
        candidates,
        cand_vecs,
    )
    deduped_expected = rank_candidates(
        [newer_subtitled_role_annotated, baseline],
        [[1.0, 0.0], [0.0, 1.0]],
        candidates,
        cand_vecs,
    )
    assert with_variant_duplicates == deduped_expected
    for row in with_variant_duplicates:
        assert "You rated a book by this author highly" in row["explanation"]
        assert not any("mixed ratings" in line for line in row["explanation"])

    # Under legacy_read_identity=True (v3 replay), exact book_identity keeps both editions
    # distinct while normalized contributor keys (#389) still credit Terry Pratchett on both.
    legacy_v3 = rank_candidates(
        [older_structured, newer_subtitled_role_annotated, baseline],
        [[1.0, 0.0], [1.0, 0.0], [0.0, 1.0]],
        [candidates[0]],
        [cand_vecs[0]],
        legacy_read_identity=True,
    )[0]
    assert any("mixed ratings" in line for line in legacy_v3["explanation"])
    assert legacy_v3["score"] < with_variant_duplicates[0]["score"]

    # Multi-exclusion under exclude_candidate_identity=True masks all matched history indices
    # across single-contributor and multi-contributor candidate branches.
    bridged_reads = [
        {
            "id": 1,
            "title": "Unrelated Foreign Title",
            "author": "Terry Pratchett",
            "isbn": "9780060853983",
            "rating": 5.0,
            "read_at": "2025-01-01",
        },
        {
            "id": 2,
            "title": "Good Omens",
            "author": "Neil Gaiman",
            "additional_authors": "Terry Pratchett",
            "openlibrary_work_id": "/works/OL262458W",
            "rating": 5.0,
            "read_at": "2025-02-01",
        },
        baseline,
    ]
    bridging_candidate = {
        "id": 99,
        "title": "Good Omens (Illustrated)",
        "author": "Neil Gaiman & Terry Pratchett",
        "isbn13": "9780060853983",
        "quality_openlibrary_work_id": "/works/OL262458W",
    }
    bridged_profile = prepare_read_profile(
        bridged_reads,
        [[1.0, 0.0], [1.0, 0.0], [0.0, 1.0]],
        retain_full_rows=False,
    )
    assert bridged_profile.size == 3
    bridged_ranked = rank_candidates_with_profile(
        bridged_profile,
        [bridging_candidate],
        [[1.0, 0.0]],
        exclude_candidate_identity=True,
        publication_era=False,
    )[0]
    baseline_only = rank_candidates(
        [baseline],
        [[0.0, 1.0]],
        [bridging_candidate],
        [[1.0, 0.0]],
        publication_era=False,
    )[0]
    assert bridged_ranked["score"] == baseline_only["score"]
    assert "You rated a book by this author highly" not in bridged_ranked["explanation"]


def test_rank_candidates_awards_full_affinity_to_translated_mononyms_without_translator_leakage():
    reads = [
        {
            **book(1, "The Odyssey", "Homer", rating=5),
            "additional_authors": "Emily Wilson (Translator)",
        },
        book(2, "Baseline Book A", "Neutral Writer A", rating=3),
        book(3, "Baseline Book B", "Neutral Writer B", rating=3),
    ]
    read_vectors = [[1.0, 0.0], [0.0, 1.0], [0.0, 1.0]]
    candidates = [
        book(10, "The Iliad", "Homer"),
        book(11, "The Iliad (Translated)", "Homer, Robert Fagles (Translator)"),
        book(12, "The Iliad (Audiobook)", "Homer / Ian McKellen (Narrator)"),
        book(13, "Medea", "Euripides, Emily Wilson (Translator)"),
    ]
    candidate_vectors = [[0.6, 0.8]] * len(candidates)

    ranked = {
        item["id"]: item
        for item in rank_candidates(reads, read_vectors, candidates, candidate_vectors)
    }

    assert ranked[10]["score"] == ranked[11]["score"] == ranked[12]["score"]
    assert ranked[11]["score"] > ranked[13]["score"]
    for cid in (10, 11, 12):
        assert "You rated a book by this author highly" in ranked[cid]["explanation"]
    assert "You rated a book by this author highly" not in ranked[13]["explanation"]


def test_normalize_explanation_items_strips_role_notes_with_nested_parentheses():
    from afterword_engine.ranking import normalize_explanation_items

    assert normalize_explanation_items(
        [
            "Lowered using books you rejected or rated poorly (author Emily Wilson (Translator))",
        ],
        author="Homer",
        additional_authors="Emily Wilson (Translator)",
    ) == [
        "Lowered using books you rejected or rated poorly (author Emily Wilson)",
    ]

    assert normalize_explanation_items(
        [
            "Raised using books you saved, imported, or positively rated (author Kurt Vonnegut, Jr. (Author), subject sci fi fantasy)",
        ],
        author="Kurt Vonnegut, Jr. (Author)",
        genres=["Sci-Fi & Fantasy"],
    ) == [
        "Raised using books you shortlisted, added to Librarr, or rated highly (author Kurt Vonnegut, subject Sci-Fi & Fantasy)",
    ]


def test_negative_llm_deltas_and_listwise_nudges_classify_and_sort_as_caveats():
    from afterword_engine.ranking import is_caveat_explanation, normalize_explanation_items

    assert is_caveat_explanation("Reduced: LLM delta (-1.20): Older classic canon") is True
    assert is_caveat_explanation("Reduced: LLM rerank (-4.00): Good secondary pick") is True
    assert is_caveat_explanation("LLM delta (-0.65): Slower pacing than favorites") is True
    assert is_caveat_explanation("LLM rerank (-1.10): Lower fit") is True

    assert is_caveat_explanation("LLM delta (+1.00): Contemporary speculative match") is False
    assert is_caveat_explanation("LLM rerank: Strong thematic fit") is False

    mixed = [
        "Reduced: LLM delta (-1.20): Older classic canon",
        "From Speculative Feed",
        "Moved up for variety so one author does not crowd your top picks",
        "LLM delta (+1.00): Contemporary speculative match",
        "Closest highly rated title: Hyperion",
        "Reduced: LLM rerank (-0.80): Secondary option",
    ]
    normalized = normalize_explanation_items(mixed)
    assert normalized == [
        "LLM delta (+1.00): Contemporary speculative match",
        "Closest highly rated title: Hyperion",
        "From Speculative Feed",
        "Moved up for variety so one author does not crowd your top picks",
        "Reduced: LLM delta (-1.20): Older classic canon",
        "Reduced: LLM rerank (-0.80): Secondary option",
    ]


def test_insert_ranked_explanation_deduplicates_and_orders_before_notes_and_caveats():
    import afterword_engine.ranking as ranking
    from afterword_engine.ranking import insert_ranked_explanation

    assert "insert_ranked_explanation" in ranking.__all__

    # Deduplicates repeated messages
    base = ["Closest highly rated title: Hyperion", "From Speculative Feed"]
    assert insert_ranked_explanation(base, "From Speculative Feed", positive=True) is base

    # Positive message inserts before "From ", "Moved up ", or caveat explanations
    assert insert_ranked_explanation(
        ["Closest highly rated title: Hyperion", "From Speculative Feed"],
        "LLM delta (+0.80): Strong match",
        positive=True,
    ) == [
        "Closest highly rated title: Hyperion",
        "LLM delta (+0.80): Strong match",
        "From Speculative Feed",
    ]
    assert insert_ranked_explanation(
        ["Moved up for variety", "Reduced: LLM delta (-0.50): Slower"],
        "Raised using books you shortlisted",
        positive=True,
    ) == [
        "Raised using books you shortlisted",
        "Moved up for variety",
        "Reduced: LLM delta (-0.50): Slower",
    ]
    assert insert_ranked_explanation(
        ["Closest highly rated title: Hyperion", "Lowered after appearing on several recent days"],
        "LLM rerank: Great fit",
        positive=True,
    ) == [
        "Closest highly rated title: Hyperion",
        "LLM rerank: Great fit",
        "Lowered after appearing on several recent days",
    ]

    # Negative messages and legacy_append=True append to the end
    assert insert_ranked_explanation(
        base, "Reduced: LLM delta (-0.60): Lower fit", positive=False
    ) == [*base, "Reduced: LLM delta (-0.60): Lower fit"]
    assert insert_ranked_explanation(
        base, "LLM delta (+0.80): Strong match", positive=True, legacy_append=True
    ) == [*base, "LLM delta (+0.80): Strong match"]

