"""Synthetic inputs for the local Find similar study. No external requests."""
from copy import deepcopy
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from afterword_engine.similar_books import local_similarities
from evaluate_reader_ranking import DAY_MS
from reader_model_data import Trial
import evaluate_similar_retrieval as run
import similar_retrieval_data as sample
import similar_retrieval_decision as gate


def _rows(name, first, second, days=(2, 1)):
    return [
        f"{name},{key},{rating},{day*DAY_MS}".encode()
        for key, rating, day in zip((second, first), (1, 5), days, strict=True)
    ]


def test_held_out_books_are_distinct_from_all_anchors_and_ties_ignore_stars(monkeypatch, tmp_path):
    monkeypatch.setattr(sample, "BLOCK", 2)
    monkeypatch.setattr(sample, "amazon_phase", lambda x: "development" if x != "late" else "test")
    monkeypatch.setattr(sample, "reader_key", lambda x: x.encode() + (b"\1" if x == "odd" else b"\0"))
    monkeypatch.setattr(sample, "_review_metadata", lambda d, _: d)
    people = {
        b"a": _rows("a", "dunes", "tunnel"),
        b"b": _rows("b", "river", "subtitle"),
        b"c": _rows("c", "copper", "forest"),
        b"d": _rows("d", "g", "h", (1, 1)),
        b"e": _rows("e", "i", "j")[:1],
        b"f": _rows("f", "k", "l"),
        b"g": _rows("g", "m", "n"),
        b"late": _rows("late", "o", "p"),
        b"odd": _rows("odd", "q", "r"),
    }
    monkeypatch.setattr(sample, "_groups", lambda p: {
        sample.AMAZON_UNFILTERED: people, sample.KINDLE: {b"f": [b"other"]},
        "Books.csv.gz": {b"g": [b"excluded"]},
    }[p.relative_to(tmp_path).as_posix()].items())
    monkeypatch.setattr(sample, "_catalog", lambda path, keys: {
        k: {"title": {
            "dunes": "Walking the Dunes",
            "subtitle": "Walking the Dunes: A Journey Through the Changing Sahara",
        }.get(k, k), "author": "C. Sample"}
        for k in keys
    })
    trials, _, counts, digest = sample.sample(tmp_path, "books", "development")
    assert counts["eligible"] == 5
    assert counts["excluded_other_format"] == counts["excluded_filtered_books"] == 1
    assert counts["excluded_cross_reader_collision"] == 1
    assert {x.target[0][1] for x in trials} == {"tunnel", "forest"}
    assert all(x.history[0][0] == DAY_MS and x.target[0][0] == 2*DAY_MS for x in trials)
    for k in people:
        people[k] = [v.replace(b",1,", b",4,") for v in people[k]]
    again, _, _, updated = sample.sample(tmp_path, "books", "development")
    assert [t.pool for t in again] == [t.pool for t in trials] and digest != updated
    with pytest.raises(ValueError):
        sample.sample(tmp_path, "books", "test", raw_limit=3)


def test_supported_results_and_score_ties_match_serving():
    choices = [
        {"id": 1, "title": "Sailing", "score": 10},
        {"id": 2, "title": "Seabirds", "score": 10},
        {"id": 3, "title": "Baking", "score": 100},
    ]
    seed = {"title": "Sailing Seabirds"}
    index = run._Index(choices, lambda r: run._features(r, None))
    similarities = index.scores(seed)
    np.testing.assert_array_equal(similarities, local_similarities([seed], choices, None))
    pages = run._compare(np.array([0.8, 0.2, 0.9]), similarities, choices)
    assert pages[0, 2] == 1
    assert pages[1].tolist() == [1, 0.5, 0]
    assert pages[2].tolist() == [0.5, 1, 0]
    assert np.all(run._compare(similarities, np.zeros(3), choices)[1:] == 0)


@pytest.mark.parametrize("pool_size", [7, 8])
@pytest.mark.parametrize("title", [
    "Kindle paperback edition 22",
    "1984 ΟΔΟΣ Straße ٢٠٠١",
    "İzmir and the Art of the Sea",
    " ".join(f"term{n}" for n in range(16)),
    " ".join(f"term{n}" for n in range(17)),
])
def test_sparse_query_matches_complete_index_on_both_sides_of_cutoffs(title, pool_size):
    choices = [
        {"title": "Book 1984", "description": "Travel on ΟΔΟΣ to İzmir"},
        {"title": "Party", "description": "Timber and wool"},
        {"title": "Sea Art", "genres": ["Art of the Sea"]},
        {"title": "Straße ٢٠٠١", "description": "term16"},
        {"title": "Paperback", "author": "Lee Rivers"},
        {"title": "Volume 22", "genres": ["Mountaineering"]},
        {"title": "Outside", "description": "term14 and term15"},
        {"title": "Term17", "description": "term3"},
    ][:pool_size]
    seed = {"title": title, "author": "Lee Rivers"}
    other = {"title": "Snow and ice", "genres": ["Mountaineering"]}
    index = run._Index(choices, lambda r: run._features(r, None))
    for query in ([seed], [seed, other]):
        expected = index.scores(*query) / len(query)
        np.testing.assert_array_equal(expected, local_similarities(query, choices, None))
        assert expected[4] > 0
        assert expected[1] == 0


def test_scores_match_frozen_67af08be_with_and_without_public_references():
    from afterword_engine.book_reference import load_book_reference
    from afterword_engine.open_catalog import load_open_catalog

    # Golden values from the study commit, independent of the optimized analyzer.
    read = {
        "title": "1984", "author": "George Orwell", "rating": 4,
        "catalog_subjects": ["Political fiction", "Dystopias"],
        "catalog_synopsis": "A forbidden diary and secret surveillance.",
    }
    listing = {
        "title": "ΣΟΣ Paperback 22", "author": "A. Example",
        "description": "The sea and the Straße.", "genres": ["Kindle Store", "Oceanography"],
    }
    choices = [
        {"title": "Animal Farm", "author": "George Orwell"},
        {"title": "Brave New World", "author": "Aldous Huxley"},
        {"title": "1984 edition 2", "author": "Other Writer"},
        {"title": "The Diary", "author": "Someone", "description": "Secret surveillance chronicles."},
        {"title": "Paperback 22", "author": "Nobody"},
        {"title": "Sea Watch", "author": "S. Lee", "genres": ["Oceanography"]},
        {"title": "ΣΟΣ", "author": "D. Chang"},
        {"title": "A Road", "author": "A. Example", "description": "Straße edition"},
    ]
    reference, catalog = load_book_reference(), load_open_catalog()
    assert reference is not None and catalog is not None
    np.testing.assert_allclose(
        local_similarities([read], choices, reference, catalog=catalog),
        [1.3894652631, 0.8138160017, 0.6500786202, 0.401504651, 0, 0, 0, 0],
        rtol=1e-6,
    )
    shared = [0.3250393101, 0.2007523255, 0, 0.2284312527, 0.3250393101, 0.3384057187]
    np.testing.assert_allclose(
        local_similarities([read, listing], choices, reference, catalog=catalog),
        [0.6947326316, 0.4069080009, *shared],
        rtol=1e-6,
    )
    np.testing.assert_allclose(
        local_similarities([read, listing], choices, None), [0.25, 0.0, *shared], rtol=1e-6,
    )


def test_panel_exercises_fit_with_three_distinct_query_shapes(monkeypatch):
    monkeypatch.setattr(run, "BLOCK", 3)
    catalog = {
        k: {"title": k, "author": "Author " + k, "description": "", "genres": []}
        for k in ("Blackbird", "Island", "Sculpture", "Feathers", "Lagoon", "Clay")
    }
    catalog["Blackbird"]["description"] = "On feathers"
    catalog["Island"]["genres"] = ["Lagoon"]
    targets = ["Clay", "Feathers", "Lagoon"]
    group = [
        Trial([(DAY_MS, seed, 5)], [(2*DAY_MS, target, rating)], targets)
        for seed, target, rating in (
            ("Blackbird", "Feathers", 4), ("Island", "Lagoon", 1), ("Sculpture", "Clay", 5),
        )
    ]
    result = run.evaluate_block((group, catalog, True))
    assert set(result) == set(gate.CELLS)
    assert result["off/read"]["high"][-1] == 1
    assert result["off/tags"]["high"][-1] == 0
    assert result["off/tags"]["low"][-1] == 1
    assert result["off/bare"]["empty"][-1] == 3
    assert result["fit/read"]["high_mrr"][0] == 2
    assert result["mixed/list"]["high_mrr"][0] == 2
    assert result["mixed/list"]["shown"][-1] >= result["native/read"]["shown"][-1]
    group[-1].target = [(DAY_MS, "Clay", 5)]
    with pytest.raises(ValueError, match="temporal"):
        run.evaluate_block((group, catalog, False))


def test_missing_hits_stay_in_denominator_and_popular_targets_cancel():
    # Every anchor retrieves only item 2. One high target is never shown.
    pages = [np.array([[0, 1], [0, 1], [0, 1]]) for _ in range(2)]
    rows = run._measures(pages, [(0, 5, 1, 4, 0, 1), (1, 4, 0, 4, 1, 0)])
    assert rows["high_mrr"] == [2, 1, 1, 1]
    assert rows["peer_high_mrr"] == [2, 0, 0, 0]
    summary = gate.summarize([rows, rows], draws=20)["metrics"]
    assert summary["high_mrr"]["challenger"] == .5
    assert summary["low_recall"] == {"readers": 0}
    assert summary["peer_high_mrr"]["vs_previous"]["ci95"] == [0, 0]


def _passing():
    def cell(n):
        metrics = {}
        for key in ("high_mrr", "peer_high_mrr", "high", "low", "low_recall", "new_author_mrr", "empty"):
            effect = .01 if key not in ("low", "empty", "low_recall") else .0
            diff = {"delta": effect, "ci95": [effect - .001, effect + .001], "draws": gate.DRAWS}
            metrics[key] = {
                "readers": n * sample.BLOCK, "challenger": .01 + effect,
                "previous": .01, "same_support": .01, "vs_previous": diff, "vs_same_support": diff,
            }
        return {"blocks": n, "draws": gate.DRAWS, "metrics": metrics}

    report = {"inputs": {"code": "digest"}, "phase": "validation", "arms": list(gate.ARMS), "populations": {}}
    for population in sample.POPULATIONS:
        report["populations"][population] = {
            "sample": "a"*64, "sampling": {"selected_blocks": 200, "selected_readers": 200 * sample.BLOCK},
            "cells": {key: cell(gate.FIT_BLOCKS if key == "fit/read" else 200) for key in gate.CELLS},
        }
    report["decision"] = gate.decision(report, report["inputs"], "validation")
    return report


def test_recomputes_gates_before_opening_test(tmp_path, monkeypatch):
    validation = _passing()
    assert validation["decision"]["pass"]
    gate.require_validation(json.loads(json.dumps(validation)), validation["inputs"])
    with pytest.raises(ValueError):
        gate.require_validation(validation, {"code": "other"})
    for key in ("native/read", "native/candidate", "off/bare", "fit/read", "mixed/list"):
        r = deepcopy(validation)
        r["populations"]["kindle"]["cells"][key]["blocks"] -= 1
        with pytest.raises(ValueError):
            gate.require_validation(r, r["inputs"])
    data = validation["populations"]["books"]["cells"]["native/read"]["metrics"]
    data["high_mrr"]["vs_previous"]["ci95"][0] = 0
    report = tmp_path / "invalid-validation.json"
    report.write_text(json.dumps(validation))
    monkeypatch.setattr(run, "inputs_version", lambda: validation["inputs"])
    monkeypatch.setattr(run, "sample", lambda *_: pytest.fail("test partition was opened"))
    with pytest.raises(ValueError, match="passing validation"):
        run.study(SimpleNamespace(phase="test", validation=report, workers=1))
