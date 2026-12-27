"""The learned projection is an optional, work-specific refinement of v5."""

import asyncio
from pathlib import Path
import sys

import numpy as np
import pytest

from afterword_engine import book_reference, open_catalog, reader_model, scoring
from afterword_engine.book_reference import ReaderProjection, load_book_reference
from afterword_engine.config import settings
from afterword_engine.database import connect, initialize, transaction
from afterword_engine.embeddings import LocalHashingEmbedder
from afterword_engine.ranking import SHORT_LOCAL_HISTORY_THROUGH, rank_candidates
from afterword_engine.reader_model import CalibratedReader, load_reader_model
from afterword_engine.scoring import score_all, score_single_book
from afterword_engine.scoring_evidence import (
    V5_SCORING_POLICY_VERSION, V10_SCORING_POLICY_VERSION, load_scoring_batch, replay_scoring_batch,
)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from build_reader_model import _pair_weights, _quantize


def _history():
    return [{"id": i + 1, "title": b.title, "author": b.author, "rating": v}
            for i, (b, v) in enumerate(zip(load_book_reference().books, [5, 4, 4.5, 2, 3, 1, 4, 5]))]


def _query(i=17):
    b = load_book_reference().books[i]
    return {"id": 9000 + i, "title": b.title, "author": b.author, "catalog_confidence": 1}


def _rank(history, candidates, model=True, exclude=False):
    return rank_candidates(
        history, [[1, 0]] * len(history), candidates, [[0, 1]] * len(candidates),
        book_reference=load_book_reference(), reader_model=load_reader_model() if model else None,
        exact_words=True, publication_era=False, exclude_candidate_identity=exclude,
    )


def test_pinned_aggregate_factors_are_aligned_finite_and_readonly():
    reference = load_book_reference()
    model = load_reader_model()
    assert len(reference.books) == 9981
    assert model.factors.shape == (len(reference.books), 32)
    assert model.response.shape == (len(reference.books), 4)
    assert model.choice_weights.shape == (8,)
    assert model.enjoyment_weights.shape == model.avoidance_weights.shape == (13,)
    for values in (
        model.factors, model.response, model.choice_weights, model.enjoyment_weights, model.avoidance_weights,
    ):
        assert np.isfinite(values).all() and not values.flags.writeable
    with np.load(reader_model._MODEL_PATH, allow_pickle=False) as archive:
        assert set(archive) == {"reference", "factors", "response", "choice", "enjoyment", "avoidance"}
        assert archive["reference"].tobytes().decode("ascii") == book_reference.REFERENCE_SHA256
        assert archive["factors"].dtype == np.int8


def test_fallbacks_do_not_read_corrupt_or_disabled_data(monkeypatch, tmp_path):
    ref = load_book_reference()
    path = tmp_path / "bad.npz"
    path.write_bytes(b"not an archive")
    for module, cls, attr, loader in [
        (reader_model, reader_model.ReaderModel, "_MODEL_PATH", reader_model.load_reader_model),
        (open_catalog, open_catalog.OpenCatalog, "_CATALOG_PATH", open_catalog.load_open_catalog),
    ]:
        with pytest.raises(ValueError, match="checksum"):
            cls.load(path)
        loader.cache_clear()
        try:
            monkeypatch.setattr(module, attr, path)
            assert loader() is None
        finally:
            loader.cache_clear()
    assert load_book_reference() is ref
    monkeypatch.setattr(settings, "community_ratings_enabled", False)
    monkeypatch.setattr(reader_model, "load_reader_model", lambda: pytest.fail("disabled"))
    monkeypatch.setattr(open_catalog, "load_open_catalog", lambda: pytest.fail("disabled"))
    assert reader_model.configured_reader_model() is None
    assert open_catalog.configured_open_catalog() is None


def test_paired_rating_loss_ignores_unknown_outcomes():
    # Scaling is deliberately held fixed. Varying a 1 to a 3 does not
    # affect the high threshold, but can change the avoidance fit.
    x = [np.array([[1.0, 2.0], [-1.0, 0.5], [0.0, 1.0], [5.0, -8.0]])]
    labels = [np.array([5, 1, 2, 0])]
    alternate = [np.array([5, 3, 2, 0])]
    assert np.array_equal(_pair_weights(x, labels, 4), _pair_weights(x, alternate, 4))
    assert not np.array_equal(_pair_weights(x, labels, 3), _pair_weights(x, alternate, 3))


def test_shrinkage_uses_only_supported_direct_works():
    h = _history()
    query = _query()
    other = {**query, "title": "Completely novel work outside this catalog"}
    missing = {**other, "author": "Unknown Writer Here"}
    for history in (h[:4], [{**r, "rating": 1} for r in h], h + [
            {**missing, "id": i, "rating": 4, "title": f"Rare work number {i}"} for i in range(100, 122)]):
        assert _rank(history, [query]) == _rank(history, [query], model=False)
    assert _rank(h, [other, missing]) == _rank(h, [other, missing], model=False)
    after = _rank(h, [query])[0]["book_reference"]
    before = _rank(h, [query], model=False)[0]["book_reference"]
    assert after["v5_points"] == before["points"]
    assert 0 < abs(after["points"] - before["points"]) <= 8
    assert -22 <= after["points"] <= 30


def test_no_gain_from_repeating_a_full_rating_window():
    ref = load_book_reference()
    model = load_reader_model()
    rows = [book.identity for book in ref.books[:25]]
    ratings = np.tile(np.arange(1, 6, dtype=float), 5)
    def response(repeats):
        reader = ReaderProjection.from_history(ref, rows * repeats, np.tile(ratings, repeats))
        fitted = CalibratedReader.fit(reader, model)
        return fitted.features(np.arange(25, 45))[1][:, 4:6]
    np.testing.assert_allclose(response(1), response(20), atol=1e-10)


@pytest.mark.parametrize("value", [128, -129, np.nan, np.inf])
def test_builder_rejects_overflow_before_casting(value):
    with pytest.raises(ValueError, match="quantized"):
        _quantize(np.array([value]), 1, np.int8)


def test_score_is_independent_of_batch_and_omits_own_rating():
    history = _history()
    query = _query()
    alone = _rank(history, [query])[0]
    many = _rank(history, [_query(i) for i in range(120, 191)] + [query])
    assert alone == many[-1]
    for stars in (0.5, 3.5, 5):
        repeated = [*history, {**query, "rating": stars}]
        assert _rank(repeated, [query], exclude=True)[0] == alone
    injected = {**query, "reader_interest": {"points": 100}, "book_reference": {"points": 100}}
    assert _rank(history, [injected])[0] == alone


def test_projection_rejects_author_indices_and_scales_with_support():
    ref = load_book_reference()
    projection = ReaderProjection.from_history(
        ref, [book.identity for book in ref.books[:6]], np.array([4.0, 5.0, 4.0, 4.0, 2.0, 2.0]),
    )
    model = CalibratedReader.fit(projection, load_reader_model())
    assert model.strength == 0.5
    assert model.combine(2, 1000) == 6
    assert model.combine(22, 1000) == 26
    assert model.combine(-20, -1000) == -22
    with pytest.raises(ValueError, match="exact work"):
        model.features(np.array([len(ref.books)]))


@pytest.mark.parametrize("semantic", [False, True])
def test_current_replay_restores_v5_without_reloading_the_public_bundles(monkeypatch, semantic):
    initialize()
    h = _history()
    query = _query()
    with transaction() as con:
        con.execute("DELETE FROM reads")
        con.execute("DELETE FROM candidates")
        con.executemany(
            "INSERT INTO reads(title,author,rating,source) VALUES(:title,:author,:rating,'test')", h,
        )
        source_id = con.execute("SELECT id FROM sources WHERE url='builtin://upcoming'").fetchone()[0]
        con.execute(
            "INSERT INTO candidates(title,author,status,normalized_key,source_id) VALUES(?,?,'new','v6',?)",
            (query["title"], query["author"], source_id),
        )
        con.execute("UPDATE candidate_quality SET quality_status='accepted',quality_score=1")
    class SemanticTestEmbedder:
        name = "fastembed"
        model = "BAAI/bge-small-en-v1.5"

        async def embed(self, texts):
            return await LocalHashingEmbedder().embed(texts)

    embedder = SemanticTestEmbedder() if semantic else LocalHashingEmbedder()
    ranked_calls = []
    original_rank = scoring.rank_candidates_with_profile

    def record_rank(*args, **kwargs):
        ranked_calls.append(kwargs)
        return original_rank(*args, **kwargs)

    monkeypatch.setattr(scoring, "rank_candidates_with_profile", record_rank)
    assert asyncio.run(score_all(embedder=embedder)) == 1
    with connect() as con:
        row = con.execute("SELECT score,score_batch_id FROM candidates").fetchone()
        batch = load_scoring_batch(con, row["score_batch_id"])
    assert batch["capture_status"] == "complete"
    decision = batch["decision"]
    assert decision["policy"]["version"] == V10_SCORING_POLICY_VERSION
    assert decision["policy"]["reader_model_sha256"] == reader_model.MODEL_SHA256
    check = asyncio.run(score_single_book(
        title=query["title"], author=query["author"], enrich=False, embedder=embedder,
    ))
    assert check["score"] == row["score"]
    assert len(ranked_calls) == 2
    assert all(call["short_semantic_history"] is semantic for call in ranked_calls)
    assert all(
        call["short_local_history_through"] == (None if semantic else SHORT_LOCAL_HISTORY_THROUGH)
        for call in ranked_calls
    )
    q = decision["candidate_inputs"][0]
    vectors = {
        (r["entity_type"], r["entity_id"]): np.frombuffer(r["vector_bytes"], dtype="<f4")
        for r in decision["vectors"]
    }
    before = rank_candidates(
        decision["rated_read_inputs"],
        [vectors["read", r["id"]] for r in decision["rated_read_inputs"]],
        [q], [vectors["candidate", q["id"]]], semantic_interests=semantic, exact_words=not semantic,
        book_reference=load_book_reference(),
    )[0]
    for module, name in [(book_reference, "load_book_reference"), (reader_model, "load_reader_model"),
                         (open_catalog, "load_open_catalog")]:
        monkeypatch.setattr(module, name, lambda: pytest.fail("replay reloaded the model"))
    result = replay_scoring_batch(batch, compare_v5=True)
    assert result["verification"]["matches_archived"]
    assert result["v5_base_scores"] == {q["id"]: before["score"]}
    assert "v5_base_scores" not in replay_scoring_batch(batch)
    # Construct the equivalent historical v5 evidence including the original explanation.
    original = {
        **decision, "policy": {**decision["policy"], "version": V5_SCORING_POLICY_VERSION},
        "candidate_inputs": [{**q, "book_reference": before["book_reference"]}],
        "candidate_outputs": [{**decision["candidate_outputs"][0], "base_score": before["score"],
                               "score": before["score"], "explanation": before["explanation"]}],
    }
    old = replay_scoring_batch(original, compare_v5=True)
    assert old["verification"]["matches_archived"]
    assert "v5_base_scores" not in old
