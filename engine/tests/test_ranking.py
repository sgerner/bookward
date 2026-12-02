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

    # Even if the newer read has a lower row ID than a later archival import,
    # explicit read_at recency wins.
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

    # Leave-one-out excludes variant editions so a read's own rating does not leak.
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

    # Sequels, article-led subtitled installments, omnibuses, and solo-authored
    # subtitled adaptations remain distinct works.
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

    # Current verified read_metadata collapses the two Solenoid editions to the newer 5★ entry,
    # while stale read_metadata on 'The Left Hand of Darkness' (1★) does NOT collapse 'The Dispossessed' (5★).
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

    # Leave-one-out excludes a decoupled candidate sharing the current verified work ID,
    # but retains the stale-metadata read when ranking the unrelated Dispossessed candidate.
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

