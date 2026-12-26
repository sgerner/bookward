"""Experimental coverage never introduces items or bypasses slate guards."""

import pytest
import json

from afterword_engine.interest_coverage import rerank_interest_coverage, replay_interest_coverage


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
