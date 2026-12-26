"""Public coverage report must not turn missing cues into negative preferences."""
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import evaluate_experience_coverage as study
from reader_model_data import Trial


def _item(i, description=""):
    return {"title": f"Novel {i}", "author": f"Author {i}", "genres": ["Fantasy"], "description": description}


def test_served_history_differs_from_diagnostic_enriched_history():
    catalog = {"h1": _item(1, "A fast-paced novel."), "h2": _item(2, "A fast-paced novel."),
               "p": _item(3, "A fast-paced novel."),
               "negated": _item(4, "This novel is not fast-paced."),
               "conflict": _item(5, "A fast-paced novel and slow-paced novel.")}
    trial = Trial([(None, "h1", 5), (None, "h2", 4)], [], ["p", "negated", "conflict"])
    served = study.measure([trial], catalog)["counts"]
    enriched = study.measure([trial], catalog, enrich_history=True)["counts"]
    assert served["history_descriptions_present"] == 0
    assert served["candidates_nonzero"] == 0 and served["candidate_abstentions"] == 3
    assert enriched["history_descriptions_present"] == 2
    assert enriched["readers_with_repeated_cue"] == 1
    assert enriched["candidates_matching_repeated_cue"] == 1
    assert enriched["candidates_nonzero"] == enriched["candidates_positive"] == 1
    assert enriched["candidate_raw_phrase_works"] == 3
    assert enriched["candidate_description_cue_works"] == 1
    assert enriched["candidate_raw_phrase_without_accepted_description_cue"] == 2
    assert enriched["candidate_raw_conflicting_family_works"] == 1
    assert "Novel" not in str(enriched)


def test_disallow_test_and_unrelated_dataset_before_file_access(tmp_path):
    with pytest.raises(ValueError, match="development and validation"):
        study.load_public(tmp_path, "books", "test")
    with pytest.raises(ValueError, match="development and validation"):
        study.load_public(tmp_path, "goodbooks", "development")
