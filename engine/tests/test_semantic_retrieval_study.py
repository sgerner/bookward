"""No provider, datasets or cached user data required."""
from collections import Counter
from contextlib import contextmanager
from copy import deepcopy
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from afterword_engine.similar_books import hybrid_similarities, typical_similarity
import evaluate_semantic_retrieval as run
from reader_model_data import Trial
import semantic_retrieval_decision as gates
import semantic_retrieval_vectors as vectors
import similar_retrieval_data as data
from similar_retrieval_decision import summarize


def test_reserved_reader_allocation_uses_independent_hash_byte_and_day_boundary(monkeypatch):
    def rows(first, last):
        return [f"user,id,5,{d * data.DAY_MS}".encode() for d in (first, last)]

    monkeypatch.setattr(data, "_groups", lambda _: iter([
        (b"even", rows(0, 1)), (b"odd", rows(3, 2)), (b"same", rows(4, 4)),
        (b"other", rows(1, 2)), (b"size", rows(0, 1)[:1]),
    ]))
    monkeypatch.setattr(data, "reader_key", lambda s: b"\x07" if s != "even" else b"\x08")
    monkeypatch.setattr(data, "amazon_phase", lambda s: "validation" if s != "other" else "test")
    assert [r[1] for r in data._eligible(None, "validation", Counter())] == [b"even"]
    assert [r[1] for r in data._eligible(None, "validation", Counter(), semantic=True)] == [b"odd"]
    with pytest.raises(ValueError):
        data.sample(Path(), "kindle", "test", raw_limit=1, semantic=True)


def test_pool_correction_uses_all_candidates_and_local_support():
    matrix = np.array([[1., 0.], [0., 1.], [0., 1.]])
    baseline = typical_similarity(matrix)
    np.testing.assert_allclose(baseline, [1 / 3, 2 / 3, 2 / 3])
    raw = np.array([0.5, 0.5, 0.6])
    terms = np.array([0., .25, 1.])
    mixed = hybrid_similarities(raw, baseline, terms)
    expected = raw - 0.5 * baseline + np.std(raw) * np.array([0., 4., 8.])
    np.testing.assert_allclose(mixed, expected)
    np.testing.assert_allclose(hybrid_similarities(raw, baseline, [-1e-12, .25, 1]), expected)
    # Zero spread suppresses lexical changes. Fit and star labels are absent.
    constant = np.ones(3)
    np.testing.assert_allclose(hybrid_similarities(constant, baseline, terms), constant - 0.5 * baseline)


def test_exact_ties_and_no_evidence_keep_distinct_denominators():
    zero = np.zeros((10, 10))
    np.testing.assert_allclose(run._page(np.zeros((1, 2))), [[.5, 1]])
    assert not run._page(zero, positive=True).any()
    ranks = run._page(zero)
    assert tuple(ranks[0, :2]) == (0, 0)
    assert tuple(ranks[0, -2:]) == (.5, 1.)
    candidates = np.eye(10)
    obs = [(i, 5 if i < 8 else 1, 1, 4, 0, 0) for i in range(10)]
    row = run._compare(zero, np.zeros(10), candidates, obs)
    summary = summarize([row], draws=20, arms=gates.ARMS)["metrics"]
    assert summary["high_mrr"]["readers"] == 8 and summary["low_recall"]["readers"] == 2
    assert summary["high_mrr"]["lexical"] == 1
    assert summary["high_mrr"]["vs_cosine"]["delta"] == 0
    assert summary["shown"]["hybrid"] == 8
    assert summary["shown"]["lexical"] == 1


def test_embedding_batch_retries_transport_and_binds_version_text_dimension_and_content(tmp_path):
    p = tmp_path / "vectors.npz"
    docs = ["one", "two"]
    expected = np.eye(2).astype(np.float32)

    def broken(texts):
        raise TimeoutError

    with pytest.raises(TimeoutError):
        vectors._batch(p, "one", docs, 2, broken)
    with pytest.raises(ValueError):
        vectors._batch(p, "one", docs, 2, lambda _: np.zeros((2, 2)))
    assert not p.exists()
    vectors._batch(p, "one", docs, 2, lambda _: expected)
    np.testing.assert_array_equal(vectors._batch(p, "one", docs, 2, broken), expected)
    for version, items, width in [("two", docs, 2), ("one", docs[::-1], 2), ("one", docs, 3)]:
        with pytest.raises(ValueError):
            vectors._batch(p, version, items, width, broken)
    with np.load(p, allow_pickle=False) as saved:
        values = dict(saved)
    np.savez(p, **{**values, "vectors": expected[::-1]})
    with pytest.raises(ValueError):
        vectors._batch(p, "one", docs, 2, broken)


def test_ollama_requires_both_loaded_and_registry_full_digests():
    model, digest, _ = vectors.OLLAMA["small"]
    endpoints = []

    def get(path):
        endpoints.append(path)
        row = {"name": model, "digest": digest if path == "/api/tags" else digest[:12] + "a" * 52}
        return SimpleNamespace(raise_for_status=lambda: SimpleNamespace(json=lambda: {"models": [row]}))

    client = SimpleNamespace(get=get)
    vectors._verify_model(client, model, digest)
    with pytest.raises(ValueError):
        vectors._verify_model(client, model, digest, loaded=True)
    assert endpoints == ["/api/tags", "/api/ps"]


def test_embedding_shapes_and_pools_do_not_depend_on_ratings(tmp_path):
    catalog = {
        k: {"title": "Title " + k, "author": "Author " + k,
            "description": "Synopsis " + k, "genres": ["Astronomy"]}
        for k in ("A", "B", "C", "D")
    }
    history = [Trial([(1, "A", 1)], [(2, "B", 5)], ["B", "D"]),
               Trial([(1, "C", 5)], [(2, "D", 1)], ["B", "D"])]
    batches = []

    def encode(docs):
        batches.append(docs)
        return [[1, 0] for doc in docs]

    version = {"backend": "bge", "embedding": {"dimensions": 2}}
    vectors.embeddings(tmp_path, version, "sample", history, catalog, encode)
    assert len(batches) == 2
    assert len(batches[0]) == 2 and len(batches[1]) == 4
    assert all("Synopsis" not in d and "Astronomy" not in d for d in batches[0])
    assert all("Synopsis" in d and "Astronomy" in d for d in batches[1])


def test_small_groups_keep_hash_order_and_each_target_once():
    pool = [f"work-{i}" for i in range(run.BLOCK)][::-1]
    group = [
        Trial([(1, "anchor", 2)], [(2, f"work-{i}", i % 5 + 1)], pool)
        for i in range(run.BLOCK)
    ]
    first, second = run._halves(group)
    assert first[0].pool == pool[60:]
    assert second[0].pool == pool[:60]
    for part in (first, second):
        assert {t.target[0][1] for t in part} == set(part[0].pool)
        assert all(t.pool == part[0].pool for t in part)


def _passing():
    cells = {}
    for k, n in gates.CELLS.items():
        blocks = 12 if n == gates.LARGE else 100
        readers = blocks * max(n, gates.BLOCK)
        metrics = {}
        for label in ("high_mrr", "high", "low", "low_recall", "new_author_mrr", "peer_high_mrr", "shown"):
            gain = .02 if label not in ("low", "low_recall", "shown") else 0.
            row = {"readers": readers, **dict.fromkeys(gates.ARMS, 8 if label == "shown" else .1)}
            row["hybrid"] += gain
            for arm in gates.ARMS[:-1]:
                row["vs_" + arm] = {"draws": gates.DRAWS, "delta": gain, "ci95": [gain-.001, gain+.001]}
            metrics[label] = row
        cells[k] = {"draws": gates.DRAWS, "blocks": blocks, "metrics": metrics}
    pop = {
        "sample": "f" * 64, "large_sample": "a" * 64,
        "sampling": {"selected_blocks": 100, "selected_readers": 12000, "before_exclusions": 40000},
        "large_sampling": {"selected_raw_readers": 12000, "selected_blocks": 12, "selected_readers": 11520},
        "cells": cells,
    }
    return {
        "inputs": {"backend": "small"}, "phase": "validation", "arms": list(gates.ARMS),
        "populations": {k: deepcopy(pop) for k in gates.POPULATIONS},
        "decision": {"pass": True, "failures": {}},
    }


def test_all_controls_counts_and_checks_recomputed_before_any_test_sample(monkeypatch, tmp_path):
    report = _passing()
    gates.require_validation(report, report["inputs"])
    with pytest.raises(ValueError):
        gates.require_validation(report, {"backend": "qwen"})
    for key in gates.CELLS:
        altered = deepcopy(report)
        altered["populations"]["books"]["cells"][key]["blocks"] -= 1
        with pytest.raises(ValueError):
            gates.require_validation(altered, report["inputs"])
    m = report["populations"]["kindle"]["cells"]["native/read"]["metrics"]
    m["peer_high_mrr"]["vs_cosine"]["ci95"][0] = 0
    path = tmp_path / "validation.json"
    path.write_text(json.dumps(report))

    @contextmanager
    def encoder(*_):
        yield {}, None

    monkeypatch.setattr(run, "encoder", encoder)
    monkeypatch.setattr(run, "_version", lambda *_: report["inputs"])
    monkeypatch.setattr(run, "sample", lambda *a, **kw: pytest.fail("opened test readers"))
    args = SimpleNamespace(phase="test", validation=path, backend="small", bge_cache=None, ollama_port=11434)
    with pytest.raises(ValueError, match="passing validation"):
        run.study(args)


def test_excess_low_hits_and_small_inventories_cannot_pass():
    valid = _passing()
    for key, shift in (("native/read", .006), ("large/bare", .02), ("off/tags", .02)):
        r = deepcopy(valid)
        row = r["populations"]["books"]["cells"][key]["metrics"]["low"]
        row["hybrid"] += shift
        row["vs_cosine"].update(delta=shift, ci95=[shift-.001, shift+.001])
        assert not gates.decision(r, r["inputs"], "validation")["pass"]
