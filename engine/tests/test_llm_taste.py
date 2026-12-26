from afterword_engine.llm_taste import (
    MAX_CONTEXT_CHARS,
    adaptive_output_tokens,
    build_taste_profile,
    context_for_books,
    render_profile,
    select_candidate_evidence,
)


def taste_history():
    return [
        {"title": "Orbital Gardens", "author": "A. Known", "rating": 5, "catalog_subjects": ["Science fiction", "Space"]},
        {"title": "The Quiet Cosmos", "author": "B. Writer", "rating": 5, "catalog_subjects": ["Science fiction", "Space"]},
        {"title": "Alien Harvest", "author": "C. Writer", "rating": 1.5, "catalog_subjects": ["Science fiction", "Space"]},
        {"title": "Winter Archive", "author": "D. Writer", "rating": 5, "catalog_subjects": ["History", "Archives"]},
        {"title": "A Map of Empires", "author": "E. Writer", "rating": 4.5, "catalog_subjects": ["History", "Archives"]},
        {"title": "Dusty Dates", "author": "F. Writer", "rating": 3, "catalog_subjects": ["History", "Archives"]},
        {"title": "Moonlit Alibi", "author": "G. Writer", "rating": 2, "catalog_subjects": ["Mystery"]},
        {"title": "The Last Clue", "author": "H. Writer", "rating": 2, "catalog_subjects": ["Mystery"]},
        {"title": "Red Herring", "author": "I. Writer", "rating": 5, "catalog_subjects": ["Mystery"]},
        {"title": "Small Kindnesses", "author": "J. Writer", "rating": 4, "catalog_subjects": ["Contemporary fiction"]},
        {"title": "Ordinary Days", "author": "K. Writer", "rating": 3.5, "catalog_subjects": ["Contemporary fiction"]},
        {"title": "Blue Morning", "author": "L. Writer", "rating": 3, "catalog_subjects": ["Contemporary fiction"]},
    ]


def taste_decisions():
    return [
        {"title": "Space Station", "author": "M. Writer", "genres": '["Science fiction"]', "saved": 1},
        {"title": "Far Colony", "author": "N. Writer", "genres": '["Science fiction"]', "saved": 1},
        {"title": "Empires at Dawn", "author": "O. Writer", "genres": '["History"]', "saved": 1},
        {"title": "Mystery House", "author": "P. Writer", "genres": '["Mystery"]', "saved": 0},
        {"title": "Hidden Clue", "author": "Q. Writer", "genres": '["Mystery"]', "saved": 0},
        {"title": "Open Secret", "author": "R. Writer", "genres": '["Mystery"]', "saved": 1},
    ]


def test_profile_keeps_distinct_interests_and_shrinks_sparse_topic_evidence():
    profile = build_taste_profile(taste_history(), taste_decisions())
    interests = {entry.label: entry for entry in profile.interests}

    assert {"Science fiction", "History", "Mystery"} <= interests.keys()
    science_fiction = interests["Science fiction"]
    raw_mean = 11.5 / 3
    assert science_fiction.rating_mean == raw_mean
    assert profile.baseline_rating < science_fiction.rating_mean
    assert profile.baseline_rating < science_fiction.rating_calibrated < science_fiction.rating_mean
    assert science_fiction.rating_confidence == 3 / 7
    assert interests["Mystery"].save_calibrated < 4 / 6


def test_half_star_readings_are_valid_evidence():
    profile = build_taste_profile(
        [{"title": "A Difficult Book", "author": "Writer", "rating": 0.5}], []
    )

    assert profile.rated_count == 1
    assert profile.rated_evidence[0].rating == 0.5


def test_profile_exposes_same_topic_contrasts_and_counterexamples_without_notes():
    history = taste_history()
    history[0]["personal_notes"] = "SECRET NOTE MUST NEVER APPEAR"
    profile = build_taste_profile(history, taste_decisions())
    rendered = render_profile(profile)

    assert any(pair.topic == "Science fiction" for pair in profile.rating_contrasts)
    assert any(item.topic == "Science fiction" for item in profile.counterexamples)
    assert "4.0★" in rendered or "5.0★" in rendered
    assert "1.5★" in rendered
    assert "SECRET NOTE MUST NEVER APPEAR" not in rendered
    assert "confidence" in rendered


def test_candidate_context_prefers_related_evidence_and_spends_more_on_unfamiliar_items():
    profile = build_taste_profile(taste_history(), taste_decisions())
    related = select_candidate_evidence(
        profile,
        {
            "title": "A New Orbit",
            "author": "A. Known",
            "genres": '["Science fiction"]',
            "description": "A story among the stars.",
        },
    )
    unfamiliar = select_candidate_evidence(
        profile,
        {"title": "An Unfamiliar Book", "author": "New Writer", "genres": "[]"},
    )

    assert "Science fiction" in related.matched_topics
    assert any("A. Known" in line or "Orbital Gardens" in line for line in related.lines)
    assert related.uncertainty < unfamiliar.uncertainty
    assert len(unfamiliar.lines) >= len(related.lines)
    assert adaptive_output_tokens((unfamiliar,)) > adaptive_output_tokens((related,))


def test_context_allocation_is_bounded_for_large_batches():
    profile = build_taste_profile(taste_history(), taste_decisions())
    books = [
        {
            "title": f"Long candidate title {index}",
            "author": f"Unfamiliar author {index}",
            "genres": "[]",
        }
        for index in range(250)
    ]
    contexts = context_for_books(profile, books)

    assert len(contexts) == len(books)
    assert sum(sum(len(line) + 1 for line in item.lines) for item in contexts) <= MAX_CONTEXT_CHARS
    assert adaptive_output_tokens(contexts) <= 16_000
