"""The public reference must stay disjoint, optional, local and replayable."""

import asyncio
import json
from pathlib import Path
import sys

import numpy as np
import pytest

from afterword_engine import book_reference
from afterword_engine.book_reference import (
    REFERENCE_SHA256, ReaderProjection, configured_book_reference, load_book_reference,
)
from afterword_engine.config import settings
from afterword_engine.database import connect, initialize, transaction
from afterword_engine.embeddings import LocalHashingEmbedder
from afterword_engine.identity import book_identity
from afterword_engine.isbn import canonical_isbn
from afterword_engine.ranking import rank_candidates
from afterword_engine.scoring import score_all, score_single_book
from afterword_engine.scoring_evidence import load_scoring_batch, replay_scoring_batch, verify_scoring_batch_replay

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from goodbooks_data import edition_isbn, partition


def _book(i, title, author, **extra):
    return {"id": i, "title": title, "author": author, **extra}


_HISTORY = [
    _book(1, "The Hobbit", "J. R. R. Tolkien", rating=5),
    _book(2, "Dune", "Frank Herbert", rating=4.5),
    _book(3, "Emma", "Jane Austen", rating=1),
    _book(4, "Persuasion", "Jane Austen", rating=0.5),
]
_TARGET = _book(10, "The Fellowship of the Ring", "J.R.R. Tolkien")


def _rank(history, candidate, reference, **kwargs):
    return rank_candidates(
        history, [[0, 1]] * len(history), [candidate], [[1, 0]],
        book_reference=reference, **kwargs,
    )[0]


def test_pinned_book_artifact_has_only_aggregate_evidence_and_unique_work_keys():
    ref = load_book_reference()
    assert len(ref.books) == len(ref.works) == 9981
    assert ref.counts.min() >= 25
    assert ref.counts.sum() == 4_009_930
    assert len(ref.books) + len(ref.authors) == len(ref.offsets)
    assert all(b.identity == book_identity(b.title, b.author) for b in ref.books)
    editions = [b.isbn13 for b in ref.books if b.isbn13]
    assert len(editions) == len(set(editions)) > 9000
    assert all(len(value) == 13 and canonical_isbn(value) == value for value in editions)
    assert ref.audience.shape == (len(ref.books), ref.choice.shape[1] + 1)
    assert ref.links.shape == ref.strengths.shape == (len(ref.books), 24)
    assert ref.links.max() < len(ref.books)
    assert np.all(ref.links != np.arange(len(ref.books))[:, None])
    assert np.all(np.diff(ref.strengths, axis=1) <= 0)
    assert 0 <= ref.strengths.min() <= ref.strengths.max() <= 1
    for array in [ref.offsets, ref.counts, ref.choice, ref.residual, ref.audience, ref.links, ref.strengths]:
        assert not array.flags.writeable
        assert np.isfinite(array).all()
    with np.load(book_reference._REFERENCE_PATH, allow_pickle=False) as archive:
        assert set(archive) == {
            "metadata", "choice", "residual", "audience", "offsets", "counts", "links", "strengths",
        }
        metadata = json.loads(archive["metadata"].tobytes())
    assert set(metadata) == {"books", "source", "url", "license", "readers", "changes"}
    assert metadata["license"].endswith("/by-sa/4.0/")
    assert metadata["readers"] == sum(partition(str(i)) == "train" for i in range(1, 53425))


def test_edition_identifiers_require_a_valid_short_code_and_agreement_with_the_release():
    assert edition_isbn("439023483", "9.78043902348e+12") == "9780439023481"
    assert edition_isbn("0439023483", "9780439023481") == "9780439023481"
    for short, long in (
        ("439023482", "9.78043902348e+12"), ("439023483", "9.78043902358e+12"),
        ("", "9780439023481"), ("439023483", "9780439023480"), ("439023483", "NaN"),
        ("0", "9780000000002"), ("439023483", ""), ("439023483", "unknown"),
        ("439023483", "9.78e+1000000"), ("439023483", "9780439023480.0"),
    ):
        assert edition_isbn(short, long) == ""


def test_co_reading_links_predict_the_target_from_other_books_only():
    from scipy.sparse import csr_matrix
    from build_book_reference import ease_rows, fit_links

    # Compare the one-inverse implementation with a separate regression for
    # every possible target, removing the outcome column before the fit.
    rng = np.random.default_rng(91)
    x = rng.choice([0.0, 0.35, 1.0], size=(300, 7), p=[0.74, 0.06, 0.2])
    x[:90, 2:4] = 1.0
    x[:60, 4] = 1.0
    links, strengths = fit_links(csr_matrix(x, dtype=np.float32), limit=3)
    expected = np.empty((7, 7))
    for i in range(7):
        other = np.arange(7) != i
        features = x[:, other]
        expected[other, i] = np.linalg.solve(
            features.T @ features + 125 * np.eye(6), features.T @ x[:, i]
        )
        expected[i, i] = 0
    dense = np.stack(list(ease_rows(csr_matrix(x, dtype=np.float32))))
    np.testing.assert_allclose(dense, expected, atol=1e-6)
    np.fill_diagonal(expected, -np.inf)
    np.testing.assert_array_equal(links, np.argsort(-expected, axis=1)[:, :3])
    actual = (strengths / 255) ** 2
    np.testing.assert_allclose(
        actual, np.take_along_axis(expected, links, axis=1).clip(0, 1), atol=0.004,
    )


def test_audience_fit_excludes_each_target_before_normalization():
    from build_book_reference import fit_audience
    from sklearn.linear_model import Ridge
    from sklearn.preprocessing import normalize

    rng = np.random.default_rng(2612)
    shelves = rng.integers(0, 2, size=(90, 7))
    readers, items = np.nonzero(shelves)
    factors = rng.normal(size=(7, 3))
    errors = rng.normal(size=len(readers))
    weights = fit_audience(readers, items, errors, factors)
    for i in range(7):
        # Independently reconstruct each audience from the remaining columns.
        others = np.arange(7) != i
        x = normalize(shelves[readers[items == i]][:, others] @ factors[others])
        y = errors[items == i]
        expected = Ridge(alpha=40).fit(x, y - y.mean())
        np.testing.assert_allclose(weights[i, :-1], expected.coef_, atol=1e-10)
        assert weights[i, -1] == pytest.approx(expected.intercept_)


def test_missing_or_changed_reference_falls_back_without_loading_pickle(tmp_path, monkeypatch):
    path = tmp_path / "alternative.npz"
    monkeypatch.setattr(book_reference, "_REFERENCE_PATH", path)
    load_book_reference.cache_clear()
    try:
        assert configured_book_reference() is None
        path.write_bytes(b"corrupt")
        load_book_reference.cache_clear()
        monkeypatch.setattr(np, "load", lambda *args, **kwargs: pytest.fail("unverified archive opened"))
        assert configured_book_reference() is None
        monkeypatch.setattr(settings, "community_ratings_enabled", False)
        monkeypatch.setattr(book_reference, "load_book_reference", lambda: pytest.fail("disabled"))
        assert configured_book_reference() is None
    finally:
        load_book_reference.cache_clear()


def test_matched_work_changes_with_reader_and_never_changes_an_unmatched_book():
    ref = load_book_reference()
    ratings = np.array([r["rating"] for r in _HISTORY])
    identities = [book_identity(r["title"], r["author"]) for r in _HISTORY]
    idx = ref.match(book_identity(_TARGET["title"], _TARGET["author"]))
    first = ReaderProjection.from_history(ref, identities, ratings)
    other = ReaderProjection.from_history(ref, identities, 5.5 - ratings)
    assert first.estimate(idx) > other.estimate(idx)
    assert first.estimate(idx) > ref.offsets[idx]
    assert _rank([], _TARGET, ref) == _rank([], _TARGET, None)
    for unknown in (
        _book(11, "The Fellowship of the Ring", "Miriam Unknownperson"),
        _book(12, "A Work", "Unknown author"), _book(13, "A Work", "Tolkien"),
    ):
        assert _rank(_HISTORY, unknown, ref) == _rank(_HISTORY, unknown, None)
    assert _rank(_HISTORY, _TARGET, ref, rating_preferences=False) == _rank(
        _HISTORY, _TARGET, None, rating_preferences=False
    )
    assert "book_reference" not in _TARGET


def test_title_and_author_match_is_stronger_than_author_proxy_and_respects_confidence():
    ref = load_book_reference()
    direct = _rank(_HISTORY, _TARGET, ref)
    proxy = _rank(_HISTORY, {**_TARGET, "title": "An Unlisted Story"}, ref)
    assert direct["book_reference"]["match"] == "work"
    assert proxy["book_reference"]["match"] == "author"
    assert 6 < direct["book_reference"]["points"] <= 22
    assert 0 < proxy["book_reference"]["points"] <= 6
    assert any("Community ratings for this book" in r for r in direct["explanation"])
    assert any("other books by this author" in r for r in proxy["explanation"])
    for conf in (0, 0.4, 1):
        item = dict(_TARGET, catalog_confidence=conf)
        baseline = _rank(_HISTORY, item, None)
        hit = _rank(_HISTORY, item, ref)
        assert hit["score"] - baseline["score"] == pytest.approx(
            conf * hit["book_reference"]["points"], abs=0.101
        )
        if not conf:
            assert not any("Community" in r for r in hit["explanation"])


def test_additional_catalog_average_never_duplicates_a_work_prior_or_changes_an_empty_profile():
    ref = load_book_reference()
    rating = {"provider": "openlibrary", "average": 1, "count": 500}
    item = {**_TARGET, "catalog_rating": rating}
    assert _rank(_HISTORY, item, ref) == {**_rank(_HISTORY, _TARGET, ref), "catalog_rating": rating}
    assert _rank([], item, None) == {**_rank([], _TARGET, None), "catalog_rating": rating}
    assert _rank(_HISTORY, item, None, rating_preferences=False) == {
        **_rank(_HISTORY, _TARGET, None, rating_preferences=False), "catalog_rating": rating,
    }
    assert any(r.startswith("Reduced: 1.00 out of 5") for r in _rank(_HISTORY, item, None)["explanation"])


def test_one_favorite_has_reading_affinity_only_for_identified_works():
    reference = load_book_reference()
    identity = book_identity("Dune", "Frank Herbert")
    favorite = ReaderProjection.from_history(reference, [identity], np.array([5.0]))
    disliked = ReaderProjection.from_history(reference, [identity], np.array([1.0]))
    assert disliked.affinity is None
    assert disliked.audience is None
    assert favorite.audience is not None
    seed = reference.works[identity]
    related = int(reference.links[seed, 0])
    book = reference.books[related]
    query = {"title": book.title, "author": book.author}
    assert favorite.affinity.score(reference, related) > 0
    assert favorite.signal(query, ())["points"] > disliked.signal(query, ())["points"]
    assert favorite.signal(query, [0]) == disliked.signal(query, ())
    unseen = {**query, "title": "An Unpublished Manuscript"}
    assert favorite.signal(unseen, ()) == disliked.signal(unseen, ())


def test_work_overlap_limits_backlist_promotions_without_weakening_cautions():
    ref = load_book_reference()
    matched = book_identity("Dune", "Frank Herbert")
    proxy = book_identity("An Unpublished Manuscript", "Frank Herbert")
    missing = book_identity("An Unlisted Work", "Unlisted Author")
    full = ReaderProjection.from_history(ref, [matched], np.array([3.0]))
    partial = ReaderProjection.from_history(ref, [matched, missing], np.array([3.0, 3.0]))
    unrelated = ReaderProjection.from_history(ref, [missing], np.array([3.0]))
    author_only = ReaderProjection.from_history(ref, [proxy], np.array([3.0]))
    for candidate in (_TARGET, {**_TARGET, "title": "An Unlisted Story"}):
        baseline = full.signal(candidate, ())["points"]
        assert baseline > 0
        scaled = partial.signal(candidate, ())["points"]
        assert baseline > scaled > unrelated.signal(candidate, ())["points"]
        assert author_only.signal(candidate, ())["points"] == pytest.approx(baseline / 4, abs=0.0001)
        assert partial.signal(candidate, [0]) == unrelated.signal(candidate, ())
        assert partial.signal(candidate, [1]) == full.signal(candidate, ())

    low = ref.books[int(np.argmin(ref.offsets[:len(ref.books)]))]
    query = {"title": low.title, "author": low.author}
    assert full.signal(query, ())["points"] < 0
    assert unrelated.signal(query, ()) == full.signal(query, ())


@pytest.mark.parametrize("target", [_TARGET, {**_TARGET, "title": "Another Unlisted Story"}])
def test_community_fit_excludes_the_targets_rating_even_for_author_proxies(target):
    ref = load_book_reference()
    expected = _rank(_HISTORY, target, ref)
    for rating in (0.5, 3, 5):
        with_target = [*_HISTORY, dict(target, rating=rating)]
        actual = _rank(with_target, target, ref, exclude_candidate_identity=True)
        assert actual == expected
        held_out = _rank([dict(target, rating=rating)], target, ref, exclude_candidate_identity=True)
        assert held_out == _rank([], target, ref)


def test_live_reference_and_exact_points_survive_archive_replay_with_model_disabled(monkeypatch):
    initialize()
    with transaction() as con:
        con.execute("DELETE FROM reads")
        con.execute("DELETE FROM candidates")
        con.executemany(
            "INSERT INTO reads(title,author,rating,source) VALUES(:title,:author,:rating,'test')",
            _HISTORY,
        )
        source_id = con.execute("SELECT id FROM sources WHERE url='builtin://upcoming'").fetchone()[0]
        con.execute(
            "INSERT INTO candidates(title,author,status,normalized_key,source_id) "
            "VALUES(?,?,'new','fellowship',?)",
            (_TARGET["title"], _TARGET["author"], source_id),
        )
        con.execute("UPDATE candidate_quality SET quality_status='accepted',quality_score=1")

    embedder = LocalHashingEmbedder()
    assert asyncio.run(score_all(embedder=embedder)) == 1
    with connect() as con:
        item = con.execute("SELECT score,score_batch_id FROM candidates").fetchone()
        evidence = load_scoring_batch(con, item["score_batch_id"])
    assert evidence["capture_status"] == "complete"
    decision = evidence["decision"]
    assert decision["policy"]["book_reference_sha256"] == REFERENCE_SHA256
    assert decision["policy"]["exact_word_similarity"] is True
    signal = decision["candidate_inputs"][0]["book_reference"]
    assert signal["match"] == "work"
    assert signal["points"] > 0
    check = asyncio.run(score_single_book(
        title=_TARGET["title"], author=_TARGET["author"], enrich=False, embedder=embedder,
    ))
    assert any("Community ratings" in r for r in check["explanation"])

    monkeypatch.setattr(settings, "community_ratings_enabled", False)
    monkeypatch.setattr(book_reference, "load_book_reference", lambda: pytest.fail("replay loaded model"))
    assert verify_scoring_batch_replay(evidence)["matches_archived"] is True
    # The optional comparison must use the original hash vectors, no v5
    # preference terms and no reference, including archived adjustments.
    archived = replay_scoring_batch(evidence, compare_v4=True)
    vectors = {
        (r["entity_type"], r["entity_id"]): np.frombuffer(r["vector_bytes"], dtype="<f4")
        for r in decision["vectors"]
    }
    query = decision["candidate_inputs"][0]
    legacy = rank_candidates(
        decision["rated_read_inputs"],
        [vectors["read", r["id"]] for r in decision["rated_read_inputs"]],
        [query], [vectors["candidate", query["id"]]], rating_preferences=False,
    )
    assert archived["v4_base_scores"] == {query["id"]: legacy[0]["score"]}
    assert legacy[0]["score"] != archived["candidate_outputs"][0]["base_score"]
    assert "v4_base_scores" not in replay_scoring_batch(evidence)
    bad = {**decision, "candidate_outputs": [{**decision["candidate_outputs"][0], "score": -1}]}
    assert "v4_base_scores" not in replay_scoring_batch(bad, compare_v4=True)
    assert asyncio.run(score_all(embedder=embedder)) == 1
    with connect() as con:
        updated = con.execute("SELECT score,score_batch_id FROM candidates").fetchone()
        new_decision = load_scoring_batch(con, updated["score_batch_id"])["decision"]
    assert updated["score"] < item["score"]
    assert "book_reference" not in new_decision["candidate_inputs"][0]
    assert new_decision["policy"]["book_reference_sha256"] is None
    availability = new_decision["policy"]["reference_availability"]
    assert availability["enabled"] is False
    assert all(value is None for key, value in availability.items() if key.endswith("_sha256"))
