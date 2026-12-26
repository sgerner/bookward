import os
from pathlib import Path
import subprocess
import sys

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
    assert unfamiliar.lines == ()
    assert adaptive_output_tokens((unfamiliar,)) > adaptive_output_tokens((related,))


def test_topic_matching_requires_exact_normalized_phrases_and_drops_generic_fiction():
    profile = build_taste_profile(
        [
            {"title": "Fine Art One", "rating": 5, "catalog_subjects": ["Fine art"]},
            {"title": "Fine Art Two", "rating": 4, "catalog_subjects": ["Fine art"]},
            {"title": "Science Fiction One", "rating": 5, "catalog_subjects": ["Science fiction"]},
            {"title": "Science Fiction Two", "rating": 4, "catalog_subjects": ["Science fiction"]},
            {"title": "Generic One", "rating": 4, "catalog_subjects": ["Fiction"]},
            {"title": "Generic Two", "rating": 4, "catalog_subjects": ["Fiction"]},
            {"title": "Art One", "rating": 5, "catalog_subjects": ["Art"]},
            {"title": "Art Two", "rating": 4, "catalog_subjects": ["Art"]},
            {"title": "Books One", "rating": 4, "catalog_subjects": ["Books"]},
            {"title": "Books Two", "rating": 4, "catalog_subjects": ["Books"]},
        ],
        [],
    )

    split_phrase = select_candidate_evidence(
        profile,
        {"title": "Fine museum art", "author": "New Writer", "genres": "[]"},
    )
    exact_phrase = select_candidate_evidence(
        profile,
        {"title": "FINE-ART collection", "author": "New Writer", "genres": "[]"},
    )
    substring = select_candidate_evidence(
        profile,
        {"title": "Cartoon anthology", "author": "New Writer", "genres": "[]"},
    )

    assert "Fine art" not in split_phrase.matched_topics
    assert "Fine art" in exact_phrase.matched_topics
    assert "Art" not in substring.matched_topics
    assert not {"Fiction", "Books"}.intersection(
        interest.label for interest in profile.interests
    )


def test_title_cues_are_not_catalog_topics_and_unrelated_evidence_is_not_added():
    title_only = build_taste_profile(
        [
            {"title": "Dragon Orchard", "rating": 5},
            {"title": "Dragon Valley", "rating": 4},
        ],
        [],
    )
    profile = build_taste_profile(taste_history(), taste_decisions())
    unrelated = select_candidate_evidence(
        profile,
        {"title": "Quartz Lullaby 847", "author": "Unknown Writer", "genres": "[]"},
    )

    assert all(not evidence.topics for evidence in title_only.rated_evidence)
    assert not title_only.interests
    assert unrelated.lines == ()


def test_candidate_evidence_keeps_relevant_like_and_dislike_examples():
    profile = build_taste_profile(taste_history(), taste_decisions())
    context = select_candidate_evidence(
        profile,
        {"title": "A Mystery", "author": "Unknown Writer", "genres": '["Mystery"]'},
    )

    assert any("rated 5.0★" in line for line in context.lines)
    assert any("rated 2.0★" in line for line in context.lines)


def test_candidate_context_budget_is_shared_evenly(monkeypatch):
    monkeypatch.setattr("afterword_engine.llm_taste.MAX_CONTEXT_CHARS", 100)
    profile = build_taste_profile(taste_history(), taste_decisions())
    contexts = context_for_books(
        profile,
        [
            {"title": f"Mystery candidate {index}", "genres": '["Mystery"]'}
            for index in range(5)
        ],
    )

    assert len(contexts) == 5
    assert all(len(context.lines) == 1 for context in contexts)
    assert max(map(lambda context: len(context.lines[0]), contexts)) - min(
        map(lambda context: len(context.lines[0]), contexts)
    ) <= 1
    assert sum(len(line) + 1 for context in contexts for line in context.lines) <= 100


def test_taste_context_is_deterministic_across_hash_seeds():
    code = """
import json
from afterword_engine.llm_taste import build_taste_profile, context_for_books, render_profile
history = [
    {"title": "Modern Art", "rating": 5, "catalog_subjects": ["Fine art", "Art history"]},
    {"title": "Old Art", "rating": 2, "catalog_subjects": ["Fine art", "Art history"]},
    {"title": "Quiet Space", "rating": 4, "catalog_subjects": ["Science fiction", "Space"]},
    {"title": "Loud Space", "rating": 2, "catalog_subjects": ["Science fiction", "Space"]},
]
profile = build_taste_profile(history, [])
books = [{"title": "A Fine Art Space", "genres": '["Art history", "Science fiction"]'}]
print(json.dumps([render_profile(profile), context_for_books(profile, books)], default=lambda value: value.__dict__))
"""
    engine_dir = Path(__file__).resolve().parents[1]
    outputs = []
    for seed in ("1", "777"):
        env = {**os.environ, "PYTHONHASHSEED": seed}
        env["PYTHONPATH"] = os.pathsep.join(
            filter(None, (env.get("PYTHONPATH"), str(engine_dir)))
        )
        completed = subprocess.run(
            [sys.executable, "-c", code],
            cwd=engine_dir,
            env=env,
            check=True,
            capture_output=True,
            text=True,
        )
        outputs.append(completed.stdout)

    assert outputs[0] == outputs[1]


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


def test_adaptive_output_tokens_reserves_thinking_space_and_caps_large_batches():
    from afterword_engine.llm_taste import CandidateEvidence

    one_book = CandidateEvidence((), 0.2, ())
    hundred_books = tuple(CandidateEvidence((), 0.8, ()) for _ in range(100))

    assert adaptive_output_tokens((one_book,)) == 8_272
    assert adaptive_output_tokens(hundred_books) == 16_000
