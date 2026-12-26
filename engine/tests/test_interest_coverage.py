"""Experimental coverage never introduces items or bypasses slate guards."""

import pytest
import json

from afterword_engine.interest_coverage import (
    rerank_interest_coverage,
    rerank_vector_interest_coverage,
    replay_interest_coverage,
    replay_vector_interest_coverage,
)


VETTED = ["space exploration", "court intrigue"]


def _book(i, subject, *, score=90, author=None, source=None):
    return {"id": i, "title": f"Book {i}", "author": author or f"Author {i}",
            "score": score, "genres": [subject], "source_id": source or i}


def _history():
    return [{**_book(i, subject), "rating": 5} for i, subject in (
        (101, "space exploration"), (102, "space exploration"),
        (103, "court intrigue"), (104, "court intrigue"))]


def _slate():
    return [_book(i, "space exploration") for i in range(1, 9)] + [_book(9, "court intrigue", score=89)]


def test_recovers_supported_missing_interest_and_replays_without_history():
    items = _slate()
    result, detail = rerank_interest_coverage(items, _history(), vetted_subjects=VETTED)
    assert detail["applied"]
    assert [r["id"] for r in result] == [1, 2, 3, 4, 5, 6, 7, 9, 8]
    assert items[-1]["id"] == 9
    assert replay_interest_coverage(json.loads(json.dumps(detail["move"])), items) == result
    changed = list(items)
    changed[0], changed[1] = changed[1], changed[0]
    with pytest.raises(ValueError):
        replay_interest_coverage(detail["move"], changed)
    changed = [dict(item) for item in items]
    changed[8]["author"] = "Different Author"
    with pytest.raises(ValueError):
        replay_interest_coverage(detail["move"], changed)


def test_insufficient_ambiguous_generic_or_duplicate_history_is_neutral():
    items = _slate()
    for history, vetted in [(_history()[:2], VETTED), (_history(), []),
                            ([{**row, "genres": ["science fiction"]} for row in _history()], ["science fiction"]),
                            (_history() + [{**_history()[2], "rating": 1}], VETTED),
                            ([{**row, "author": "Same Writer"} for row in _history()], VETTED)]:
        result, report = rerank_interest_coverage(items, history, vetted_subjects=vetted)
        assert result == items
        assert not report["applied"]
    ambiguous = _history()
    ambiguous[0]["genres"] = VETTED
    result, report = rerank_interest_coverage(items, ambiguous, vetted_subjects=VETTED)
    assert result == items and not report["applied"]


def test_score_and_author_and_series_safeguards():
    items = _slate()
    items[8]["score"] = 87
    assert not rerank_interest_coverage(items, _history(), vetted_subjects=VETTED)[1]["applied"]
    items = _slate()
    items[8]["author"] = _history()[2]["author"]
    assert not rerank_interest_coverage(items, _history(), vetted_subjects=VETTED)[1]["applied"]
    items = _slate()
    items[8]["author"] = items[0]["author"]
    items[1]["author"] = items[0]["author"]
    assert not rerank_interest_coverage(items, _history(), vetted_subjects=VETTED)[1]["applied"]
    items = _slate()
    items[8]["source_id"] = 1
    items[1]["source_id"] = items[2]["source_id"] = 1
    assert not rerank_interest_coverage(items, _history(), vetted_subjects=VETTED)[1]["applied"]


def test_near_duplicate_vectors_block_move_missing_vectors_do_not_invent_similarity():
    items = _slate()
    vectors = {1: [1, 0], 9: [1, 0]}
    assert not rerank_interest_coverage(items, _history(), vetted_subjects=VETTED, candidate_vectors=vectors)[1]["applied"]
    assert rerank_interest_coverage(items, _history(), vetted_subjects=VETTED, candidate_vectors={})[1]["applied"]


def test_original_displacement_fence_and_invalid_scores():
    items = _slate()
    positions = {item["id"]: i for i, item in enumerate(items)}
    assert rerank_interest_coverage(items, _history(), vetted_subjects=VETTED, original_positions=positions)[1]["applied"]
    positions[8], positions[2] = positions[2], positions[8]
    fenced, _ = rerank_interest_coverage(items, _history(), vetted_subjects=VETTED, original_positions=positions)
    assert all(abs(positions[item["id"]] - index) <= 6 for index, item in enumerate(fenced))
    assert fenced[7]["id"] == 8
    positions[8], positions[2] = positions[2], positions[8]
    positions[9], positions[1] = positions[1], positions[9]
    result, detail = rerank_interest_coverage(items, _history(), vetted_subjects=VETTED, original_positions=positions)
    assert result == items and detail["reason"] == "invalid_original_positions"
    items[-1]["score"] = float("nan")
    assert not rerank_interest_coverage(items, _history(), vetted_subjects=VETTED)[1]["applied"]


def _vector_history():
    return [
        {"id": 101, "title": "Loved Space Story", "author": "Aster Writer", "rating": 5},
        {"id": 102, "title": "Loved Space Journey", "author": "Beryl Writer", "rating": 4},
        {"id": 103, "title": "Loved Court Story", "author": "Cedar Writer", "rating": 5},
        {"id": 104, "title": "Loved Court Journey", "author": "Dune Writer", "rating": 4},
    ]


def _vector_slate():
    return [
        _book(i, "", score=90 - i / 10, author=f"Top Author {i}")
        for i in range(1, 9)
    ] + [_book(9, "", score=89, author="Incoming Author")]


def _vector_inputs():
    history_vectors = {101: [1, 0, 0, 0], 102: [0.98, 0.02, 0, 0],
                       103: [0, 1, 0, 0], 104: [0.02, 0.98, 0, 0]}
    candidate_vectors = {i: [1, 0, 0, 0] for i in range(1, 9)}
    candidate_vectors[9] = [0, 1, 0, 0]
    return history_vectors, candidate_vectors


def test_vector_interest_swap_is_conservative_and_exactly_replayable():
    items = _vector_slate()
    history_vectors, candidate_vectors = _vector_inputs()
    positions = {item["id"]: index for index, item in enumerate(items)}
    result, diagnostics = rerank_vector_interest_coverage(
        items,
        _vector_history(),
        history_vectors,
        candidate_vectors,
        original_positions=positions,
    )

    assert diagnostics["applied"] is True
    assert diagnostics["before_covered"] == 1
    assert diagnostics["after_covered"] == 2
    assert result[0:5] == items[0:5]
    assert replay_vector_interest_coverage(
        json.loads(json.dumps(diagnostics["move"])),
        items,
        candidate_vectors,
        original_positions=positions,
    ) == result

    changed_vectors = dict(candidate_vectors)
    changed_vectors[9] = [1, 0, 0, 0]
    with pytest.raises(ValueError):
        replay_vector_interest_coverage(
            diagnostics["move"], items, changed_vectors, original_positions=positions
        )


def test_vector_interest_weak_ambiguous_negative_and_repeated_author_abstain():
    items = _vector_slate()
    history = _vector_history()
    history_vectors, candidate_vectors = _vector_inputs()

    one_interest = history[:2]
    result, detail = rerank_vector_interest_coverage(
        items, one_interest, {key: history_vectors[key] for key in (101, 102)}, candidate_vectors
    )
    assert result == items and not detail["applied"]

    ambiguous_vectors = dict(candidate_vectors)
    ambiguous_vectors[9] = [1, 1, 0, 0]
    result, detail = rerank_vector_interest_coverage(
        items, history, history_vectors, ambiguous_vectors
    )
    assert result == items and not detail["applied"]

    negative_history = [*history, {"id": 105, "title": "Disliked Court", "author": "Low Author", "rating": 1}]
    negative_vectors = {**history_vectors, 105: [0, 1, 0, 0]}
    result, detail = rerank_vector_interest_coverage(
        items, negative_history, negative_vectors, candidate_vectors
    )
    assert result == items and not detail["applied"]

    repeated_author = [dict(item) for item in items]
    repeated_author[-1]["author"] = repeated_author[0]["author"]
    result, detail = rerank_vector_interest_coverage(
        repeated_author, history, history_vectors, candidate_vectors
    )
    assert result == repeated_author and not detail["applied"]


def test_vector_interest_respects_score_and_original_displacement_caps():
    items = _vector_slate()
    history_vectors, candidate_vectors = _vector_inputs()
    items[8]["score"] = items[7]["score"] - 2.01
    result, detail = rerank_vector_interest_coverage(
        items, _vector_history(), history_vectors, candidate_vectors
    )
    assert result == items and not detail["applied"]

    items = _vector_slate()
    positions = {item["id"]: index for index, item in enumerate(items)}
    positions[9], positions[1] = positions[1], positions[9]
    result, detail = rerank_vector_interest_coverage(
        items,
        _vector_history(),
        history_vectors,
        candidate_vectors,
        original_positions=positions,
    )
    assert result == items and detail["reason"] == "invalid_guard"


def test_vector_interest_uses_pre_slate_origin_for_combined_displacement_fence():
    items = _vector_slate() + [
        _book(i, "", score=80 - i / 10, author=f"Tail Author {i}")
        for i in range(10, 17)
    ]
    history_vectors, candidate_vectors = _vector_inputs()
    # Model a post-diversification slate where candidate 9 has already used
    # six positions from its pre-slate rank. Moving it into the top-eight again
    # must be rejected by the original-position fence.
    pre_slate_positions = {int(item["id"]): index for index, item in enumerate(items)}
    pre_slate_positions[9], pre_slate_positions[15] = (
        pre_slate_positions[15],
        pre_slate_positions[9],
    )

    without_origin_fence, no_fence_detail = rerank_vector_interest_coverage(
        items, _vector_history(), history_vectors, candidate_vectors
    )
    fenced, fenced_detail = rerank_vector_interest_coverage(
        items,
        _vector_history(),
        history_vectors,
        candidate_vectors,
        original_positions=pre_slate_positions,
    )

    assert no_fence_detail["applied"] is True
    assert without_origin_fence[5]["id"] == 9
    assert fenced == items
    assert fenced_detail["reason"] == "no_safe_move"
