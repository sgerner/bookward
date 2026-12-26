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
    shared_context_for_books,
)
from afterword_engine.llm_scoring import OUTPUT_SCHEMA, TASTE_INSTRUCTIONS, build_request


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
from afterword_engine.llm_taste import (
    build_taste_profile,
    context_for_books,
    render_profile,
    shared_context_for_books,
)
history = [
    {"title": "Modern Art", "rating": 5, "catalog_subjects": ["Fine art", "Art history"]},
    {"title": "Old Art", "rating": 2, "catalog_subjects": ["Fine art", "Art history"]},
    {"title": "Quiet Space", "rating": 4, "catalog_subjects": ["Science fiction", "Space"]},
    {"title": "Loud Space", "rating": 2, "catalog_subjects": ["Science fiction", "Space"]},
]
profile = build_taste_profile(history, [])
books = [{"title": "A Fine Art Space", "genres": '["Art history", "Science fiction"]'}]
large_books = [
    {"title": f"Candidate {index}", "genres": '["Art history", "Science fiction"]'}
    for index in range(40)
]
print(json.dumps([
    render_profile(profile),
    context_for_books(profile, books),
    shared_context_for_books(profile, large_books),
], default=lambda value: value.__dict__))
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


def _mixed_evidence_profile():
    history = [
        {"title": "Fine Art One", "author": "Art Writer", "rating": 5, "catalog_subjects": ["Fine art"]},
        {"title": "Fine Art Two", "author": "Art Writer", "rating": 1.5, "catalog_subjects": ["Fine art"]},
    ]
    decisions = [
        {"title": "Mystery Save One", "author": "Mystery Writer", "saved": 1, "genres": '["Mystery"]'},
        {"title": "Mystery Reject One", "author": "Mystery Writer", "saved": 0, "genres": '["Mystery"]'},
    ]
    return build_taste_profile(history, decisions)


def _candidate(index, genre):
    return {
        "title": f"New {genre} Candidate {index}",
        "author": "New Writer",
        "release_date": "2020-01-01",
        "genres": f'["{genre}"]',
        "description": "A new candidate.",
    }


def test_large_batch_shared_evidence_keeps_per_book_positive_and_negative_examples():
    profile = _mixed_evidence_profile()
    books = [
        _candidate(index, "Fine art" if index % 2 == 0 else "Mystery")
        for index in range(100)
    ]

    contexts, shared = shared_context_for_books(profile, books)
    request = build_request("model", [], [], books, profile)
    request_books_text = request["messages"][0]["content"][1]["text"]
    request_table = request["messages"][0]["content"][2]["text"]
    table_rows = shared.splitlines()[1:]
    evidence_by_id = {row.split(" ", 1)[0]: row for row in table_rows}
    refs_by_book = {
        index: context.lines[0]
        .removeprefix("Examples: ")
        .split(",")
        for index, context in enumerate(contexts, 1)
        if context.lines
    }

    art_rows = [evidence_by_id[ref] for ref in refs_by_book[1]]
    mystery_rows = [evidence_by_id[ref] for ref in refs_by_book[2]]
    assert any("5★" in row for row in art_rows)
    assert any("1.5★" in row for row in art_rows)
    assert any(" saved" in row for row in mystery_rows)
    assert any(" rejected" in row for row in mystery_rows)
    assert len(contexts) == 100
    assert all(context.lines for context in contexts)
    assert len(table_rows) == 4  # Repeated evidence is shared across all 100 candidates.
    for index in range(2, 101, 2):
        rows_for_book = [evidence_by_id[ref] for ref in refs_by_book[index]]
        assert any(" saved" in row for row in rows_for_book)
        assert any(" rejected" in row for row in rows_for_book)
    for index in range(1, 101, 2):
        rows_for_book = [evidence_by_id[ref] for ref in refs_by_book[index]]
        assert any("5★" in row for row in rows_for_book)
        assert any("1.5★" in row for row in rows_for_book)
    assert len(shared) + sum(
        len(line) + 1 for context in contexts for line in context.lines
    ) <= MAX_CONTEXT_CHARS
    assert "Examples" in request_books_text
    assert "SHARED READER EXAMPLES" not in request_books_text
    assert request_table == shared
    assert request["max_tokens"] == 16_000


def test_each_large_batch_book_keeps_a_relevant_contrast_and_author_match():
    # A relevance tie used to select two likes for every author, then add
    # just one negative example for the entire batch.
    history = [
        {
            "author": f"Writer {i}",
            "title": f"Volume {i} number {j} with a deliberately very long and specific title",
            "rating": rating,
            "catalog_subjects": ["A specialist subject with a long name"],
        }
        for i in range(100)
        for j, rating in enumerate((5, 4, 1.5))
    ]
    profile = build_taste_profile(history, [])
    books = [{**_candidate(i, "Other"), "author": f"WRITER {i}"} for i in range(100)]
    contexts, table = shared_context_for_books(profile, books)
    rows = {line.split(" ")[0]: line for line in table.splitlines()[1:]}
    assert len(contexts) == 100 and len(rows) == 200
    assert "same author" in table
    for i, context in enumerate(contexts):
        tokens = context.lines[0].removeprefix("Examples: ").split(",")
        assert len(tokens) == 2 and all(token.endswith("*") for token in tokens)
        positive, negative = (rows[token[:-1]] for token in tokens)
        assert f"5★: Volume {i} number 0" in positive
        assert f"1.5★: Volume {i} number 2" in negative
    assert len(table) + sum(len(c.lines[0]) + 1 for c in contexts) <= MAX_CONTEXT_CHARS


def test_large_batch_preserves_rating_and_save_decision_outcomes_together():
    history = [
        {"title": "Fine Art One", "rating": 5, "catalog_subjects": ["Fine art"]},
        {"title": "Fine Art Two", "rating": 1.5, "catalog_subjects": ["Fine art"]},
    ]
    decisions = [
        {"title": "Fine Art Saved", "genres": '["Fine art"]', "saved": 1},
        {"title": "Fine Art Rejected", "genres": '["Fine art"]', "saved": 0},
    ]
    profile = build_taste_profile(history, decisions)
    books = [_candidate(index, "Fine art") for index in range(100)]

    contexts, shared = shared_context_for_books(profile, books)
    rows = shared.splitlines()[1:]
    first_refs = contexts[0].lines[0].removeprefix("Examples: ").split(",")

    assert any("5★" in row for row in rows)
    assert any("1.5★" in row for row in rows)
    assert any(" saved" in row for row in rows)
    assert any(" rejected" in row for row in rows)
    assert len(first_refs) == 4
    assert len(shared) + sum(
        len(line) + 1 for context in contexts for line in context.lines
    ) <= MAX_CONTEXT_CHARS


def test_taste_policy_version_tracks_shared_evidence_prompt():
    from afterword_engine.llm_scoring import _prediction_model

    assert _prediction_model("model", taste_enabled=True) == "model:taste-v2"
    assert _prediction_model("model", taste_enabled=False) == "model"


def test_twenty_book_prompt_keeps_existing_inline_evidence_layout():
    profile = _mixed_evidence_profile()
    books = [_candidate(index, "Fine art") for index in range(20)]
    contexts = context_for_books(profile, books)
    request = build_request("model", [], [], books, profile)
    expected_lines = []
    for number, (book, context) in enumerate(zip(books, contexts, strict=True), 1):
        line = f"{number} | {book['title']} | {book['author']} | 2020 | Fine art | A new candidate."
        if context.lines:
            level = "uncertain" if context.uncertainty >= 0.5 else "supported"
            line += f"\n  Relevant reader evidence ({level}): " + "; ".join(context.lines)
        expected_lines.append(line)

    expected_books_text = (
        "BOOKS TO PREDICT (number | title | author | listed year | genres | description)\n"
        + "\n".join(expected_lines)
    )
    assert request == {
        "model": "model",
        "max_tokens": adaptive_output_tokens(contexts),
        "system": TASTE_INSTRUCTIONS,
        "messages": [
            {
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "text": render_profile(profile),
                        "cache_control": {"type": "ephemeral"},
                    },
                    {"type": "text", "text": expected_books_text},
                ],
            }
        ],
        "output_config": {
            "effort": "low",
            "format": {"type": "json_schema", "schema": OUTPUT_SCHEMA},
        },
    }


def test_shared_context_handles_one_book_and_falls_back_fairly_for_huge_batches():
    from afterword_engine.llm_taste import Evidence, ReaderTasteProfile

    profile = _mixed_evidence_profile()
    one_contexts, one_table = shared_context_for_books(
        profile, [_candidate(1, "Fine art")]
    )
    assert one_contexts[0].lines == ("Examples: E1,E2",)
    assert "Fine Art One" in one_table
    assert "Fine Art Two" in one_table

    evidence = tuple(
        Evidence("rating", f"Work {index}", f"Writer {index}", (), 5.0, None, index)
        for index in range(600)
    )
    huge_profile = ReaderTasteProfile(3.5, 600, 0, (), (), (), evidence, ())
    huge_books = [
        {
            "title": f"Candidate {index}",
            "author": f"Writer {index}",
            "genres": "[]",
        }
        for index in range(600)
    ]
    huge_contexts, huge_table = shared_context_for_books(huge_profile, huge_books)

    assert huge_table == ""
    assert len(huge_contexts) == 600
    assert all(context.lines for context in huge_contexts)
    assert sum(
        len(line) + 1 for context in huge_contexts for line in context.lines
    ) <= MAX_CONTEXT_CHARS
