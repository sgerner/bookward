"""Experimental cues must remain explicit, bounded and reproducible."""
import json
import math

import pytest

from afterword_engine.reading_experience import ExperienceProfile, extract_experience


def test_explicit_cues_and_provenance_without_plot_or_private_notes():
    book = {
        "pace": "fast", "moods": '["dark", "hopeful", "unknown"]',
        "genres": '["character-driven", "Fantasy", "lyrical prose"]',
        "description": "This novel has a detailed analysis and a nonlinear narrative.",
        "review": "slow-paced and plot-driven", "notes": "spare prose",
    }
    assert extract_experience(book) == {
        "depth_detailed": "description", "focus_character": "subject", "mood_dark": "recorded",
        "mood_hopeful": "recorded", "pace_fast": "recorded", "prose_lyrical": "subject",
        "structure_nonlinear": "description",
    }


@pytest.mark.parametrize("description", [
    "This novel is not fast-paced.", "The novel lacks a fast-paced narrative.",
    "This novel may have a fast-paced narrative.", "Is this a fast-paced novel?",
    'The novel is called "fast-paced" by one critic.', "The book is unlike a fast-paced thriller.",
    "The character plays a fast-paced game.", "This novel is 'fast-paced'.",
    "This novel features a fast-paced card game.",
    "A fantasy book about friendship and betrayal.",
])
def test_negated_uncertain_quoted_and_irrelevant_text_is_unknown(description):
    assert not extract_experience({"description": description})


def test_conflicts_and_malformed_inputs_are_neutral():
    assert extract_experience({"pace": "slow, fast", "moods": "not json", "genres": {"slow-paced": True}}) == {}
    assert extract_experience({"genres": ["slow-paced", "fast-paced", "character-driven", "plot-driven"]}) == {}
    assert extract_experience({"pace": "slow", "description": "A fast-paced novel."}) == {"pace_slow": "recorded"}
    assert extract_experience({"description": ["fast-paced novel"]}) == {}
    assert extract_experience(None) == {}
    assert extract_experience({"description": "fast-paced novel" * 10000}) == {}


def _read(i, rating, **extra):
    return {"id": i, "rating": rating, "pace": "fast", **extra}


def test_shrinkage_polarity_exclusion_and_bounds():
    candidate = {"pace": "fast"}
    one = ExperienceProfile.from_history([_read(1, 5)])
    assert one.adjustment(candidate).points == 0
    two = ExperienceProfile.from_history([_read(1, 5), _read(2, 4)])
    result = two.adjustment(candidate)
    assert result.points == 1
    assert result.explanation and "favors" in result.explanation
    assert two.adjustment(candidate, excluded_ids=[1]).points == 0
    mixed = ExperienceProfile.from_history([_read(1, 5), _read(2, 1)])
    assert mixed.adjustment(candidate).points == 0
    negative = ExperienceProfile.from_history([_read(1, 1), _read(2, 2)])
    assert negative.adjustment(candidate).points == -1
    assert negative.adjustment(candidate).explanation.startswith("Reduced:")
    large = ExperienceProfile.from_history([_read(i, 5) for i in range(1, 1001)])
    assert 0 < large.adjustment(candidate).points <= 4
    assert large.adjustment({"pace": "slow"}).points == 0


def test_dnf_only_specific_taste_affecting_reason_and_no_unrelated_cues():
    def dnf(i, reason, **kw):
        return {"id": i, "status": "dnf", "dnf_reason": reason,
                "pace": "fast", "genres": ["lyrical prose"], **kw}
    rows = [dnf(1, "pacing"), dnf(2, "pacing"), dnf(3, "wrong_mood"),
            dnf(4, "pacing", affects_taste=False), dnf(5, "pacing", affects_taste="yes"),
            dnf(6, "lost_interest")]
    profile = ExperienceProfile.from_history(rows)
    assert profile.adjustment({"pace": "fast"}).points == -1
    assert profile.adjustment({"genres": ["lyrical prose"]}).points == 0
    assert ExperienceProfile.from_history([dnf(1, "writing_style"), dnf(2, "writing_style")]).adjustment({"genres": ["lyrical prose"]}).points < 0
    assert ExperienceProfile.from_history([dnf(1, "wrong_mood", affects_taste=True), dnf(2, "wrong_mood", affects_taste=True)]).adjustment({"pace": "fast"}).points == 0


def test_dimension_rating_replaces_overall_rating_only_on_relevant_dimension():
    rows = [{"id": i, "rating": 5, "genres": ["lyrical prose", "character-driven"],
             "review_dimensions": {"writing": 1, "characters": 5}} for i in (1, 2)]
    profile = ExperienceProfile.from_history(rows)
    assert profile.adjustment({"genres": ["lyrical prose"]}).points < 0
    assert profile.adjustment({"genres": ["character-driven"]}).points > 0
    # Neutral direct rating must not fall back to the overall rating.
    for row in rows:
        row["review_dimensions"]["writing"] = 3
    assert ExperienceProfile.from_history(rows).adjustment({"genres": ["lyrical prose"]}).points == 0


def test_description_is_weaker_and_marketing_is_disclosed():
    rows = [{"id": i, "rating": 5, "description": "This is a fast-paced novel."} for i in (1, 2)]
    candidate = {"pace": "fast"}
    result = ExperienceProfile.from_history(rows).adjustment(candidate)
    assert 0 < result.points < 1
    assert result.explanation.startswith("Catalog descriptions suggest")
    direct = ExperienceProfile.from_history([_read(1, 5), _read(2, 5)])
    assert "Catalog descriptions" in direct.adjustment({"description": "A fast-paced novel."}).explanation


def test_duplicate_ids_exclusions_and_invalid_ratings_do_not_make_evidence():
    rows = [_read(1, 5), _read(1, 5), _read(2, math.inf), _read(3, True),
            _read(4, 5, exclude_from_recommendations=True), _read(5, 0), _read(6, 3.5),
            _read(7, 10 ** 1000)]
    assert not ExperienceProfile.from_history(rows).observations


def test_replay_round_trip_and_strict_validation():
    profile = ExperienceProfile.from_history([_read(1, 5), _read(2, 5)])
    encoded = json.loads(json.dumps(profile.to_dict()))
    restored = ExperienceProfile.from_dict(encoded)
    assert restored.adjustment({"pace": "fast"}) == profile.adjustment({"pace": "fast"})
    cues = extract_experience({"pace": "fast"})
    assert restored.adjustment_from_cues(json.loads(json.dumps(cues))) == profile.adjustment({"pace": "fast"})
    with pytest.raises(ValueError):
        restored.adjustment_from_cues({"pace_fast": "recorded", "pace_slow": "recorded"})
    assert "description" not in json.dumps(encoded)
    for invalid in [
        {"version": 2, "observations": []},
        {"version": 1, "observations": [{"id": 1, "cues": [["pace_fast", [], 1]]}]},
        {"version": 1, "observations": [{"id": 1, "cues": [["pace_fast", "recorded", True]]}]},
        {"version": 1, "observations": [{"id": 1, "cues": [["invented", "recorded", 1]]}]},
        {"version": 1, "observations": [{"id": 1, "cues": [["pace_fast", "recorded", 1], ["pace_slow", "recorded", 1]]}]},
        {"version": 1, "observations": [{"id": 1, "cues": [["pace_fast", "recorded", 1]]}] * 2},
    ]:
        with pytest.raises(ValueError):
            ExperienceProfile.from_dict(invalid)
