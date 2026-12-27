"""Checks for sparse metadata ranking and independent public review groups."""
from pathlib import Path
import random
import sys

import pytest

from afterword_engine.ranking import LOCAL_CONFIDENCE_MIN_RATINGS, _personal_confidence, rank_candidates

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import catalog_confidence_data as data
import evaluate_catalog_confidence as study
import evaluate_reader_ranking as ranking


def test_preference_confidence_never_improves_an_uncertain_identity():
    for identity in (0.0, 0.4, None):
        assert _personal_confidence(0.5, identity, 8, 10, False) == 0.5
    assert _personal_confidence(0.5, 1, 8, 10, False) == 0.75
    assert _personal_confidence(0.5, 1, 8, 1, False) == 0.525
    assert _personal_confidence(0.5, 1, 8, 100, True) == 0.625
    assert _personal_confidence(0.5, 1, 8, 500, True) == 0.625
    assert _personal_confidence(0.5, 1, -8, 100, True) == 1


def _score(history, candidate, **options):
    return rank_candidates(
        history, [[1.0, 0.0]] * len(history), [candidate], [[0.0, 1.0]],
        exact_words=True, semantic_interests=False, reader_interests=True,
        calibrated_topics=True, publication_era=False, **options,
    )[0]


@pytest.mark.parametrize("stars", [1, 5])
def test_only_direct_preferences_recover_when_descriptions_are_missing(stars):
    history = [
        {"id": i, "title": f"Volume {i}", "author": "A Smith" if i < 3 else f"Author {i}",
         "rating": stars if i < 3 else 3}
        for i in range(1, 11)
    ]
    candidate = {"id": 40, "title": "Fireflies", "author": "A Smith", "catalog_confidence": 1}
    original = _score(history, candidate)
    active = {"min_personal_ratings": LOCAL_CONFIDENCE_MIN_RATINGS}
    result = _score(history, candidate, **active)
    assert original["metadata_confidence"] == result["metadata_confidence"] == 0.45
    assert (result["score"] - original["score"]) * (stars - 3) > 0

    for other in (
        {**candidate, "catalog_confidence": 0.0},
        {**candidate, "description": "A sentence. " * 60, "genres": ["Music", "Jazz", "Spain", "Art"]},
        {**candidate, "author": "Unaffiliated", "source_weight": 1.25, "llm_adjustment": 7.5},
    ):
        assert _score(history, other) == _score(history, other, **active)
    assert _score(history, candidate, rating_preferences=False) == _score(
        history, candidate, rating_preferences=False, **active,
    )


def test_personal_confidence_counts_distinct_ratings_after_exclusions():
    history = [
        {"id": i, "title": f"Book {i}", "author": "A Smith" if i == 1 else f"Author {i}",
         "rating": 5 if i == 1 else 3}
        for i in range(1, 11)
    ]
    candidate = {"id": 40, "title": "Fireflies", "author": "A Smith", "catalog_confidence": 1}
    active = {"min_personal_ratings": LOCAL_CONFIDENCE_MIN_RATINGS}
    assert LOCAL_CONFIDENCE_MIN_RATINGS == 10
    assert _score(history, candidate, **active) == _score(history, candidate, min_personal_ratings=1)
    assert _score(history, candidate, **active)["score"] > _score(history, candidate)["score"]
    earlier = history[:-1]
    # Duplicate imports and unrated books cannot lift nine distinct ratings over the threshold.
    padded = [*earlier, {**earlier[1], "id": 35}, {**history[-1], "rating": None}]
    assert _score(padded, candidate, **active) == _score(padded, candidate)
    assert _score(earlier, candidate, min_personal_ratings=1)["score"] > _score(earlier, candidate)["score"]
    # In a historical lookup the candidate itself would otherwise be the tenth work.
    for reads in (earlier, history):
        with_candidate = [*reads, {**candidate, "id": 99, "rating": 1}]
        assert _score(with_candidate, candidate, exclude_candidate_identity=True, **active) == _score(
            reads, candidate, **active,
        )


def _rows(before, after):
    return [
        f"user,k{i},4,{data.CUTOFF + (i-before)*data.DAY_MS}".encode()
        for i in range(before + after)
    ]


def test_excludes_old_reader_populations_before_using_metadata():
    for before, after in [(10, 8), (0, 18), (17, 0), (49, 0), (6, 6)]:
        assert data.eligible(_rows(before, after), "kindle") is None
    assert data.eligible(_rows(9, 10), "kindle") == data.eligible(_rows(9, 10)[::-1], "kindle")
    assert data.eligible(_rows(18, 0), "books")
    assert data.eligible(_rows(25, 24), "long") is None
    assert data.eligible(_rows(49, 0), "long")
    assert data.eligible(_rows(5, 0), "cold-books")
    assert data.eligible(_rows(5, 0)[:-1] + _rows(5, 0)[-2:-1], "cold-books") is None
    with pytest.raises(ValueError, match="partition"):
        list(data._histories(Path("never-read"), "kindle", "unknown"))
    with pytest.raises(ValueError, match="reserved"):
        data.load(Path("never-read"), "crossing", "development")


def _group(readers, size, *, timed=True):
    histories, catalog = [], {}
    for u in range(readers):
        events = []
        for j in range(size):
            key = f"k{u}v{j}"
            catalog[key] = {
                "title": f"Story {key}", "author": f"Writer {u}" if j != size - 1 else f"Stranger {u}",
                "description": f"Journey to the mountains near {key}", "genres": ["Travel"],
            }
            stamp = data.CUTOFF + (j - 4) * data.DAY_MS + u if timed else None
            events.append((stamp, key, 5 if j % 2 else 1))
        histories.append((u, events))
    return histories, catalog


def test_separate_days_and_later_choices_survive_deduplication():
    group, catalog = _group(data.BLOCK, 20)
    day, _, _ = group[0][1][9]
    group[0][1][10] = (day + 10, "k0v10", 5)
    trials, counts = data.prepare(group, catalog, "books")
    assert counts["readers"] == data.BLOCK
    first = next(t for t in trials if t.history[0][1] == "k0v0")
    assert len(first.history) == 11 and len(first.target) == 9
    assert all(len(t.pool) == len(t.target) + 32 for t in trials)
    first.history[-1] = (first.target[0][0], "k0v10", 5)
    with pytest.raises(ValueError, match="temporal"):
        study._trial_inputs(first, catalog, "native", 0)


@pytest.mark.parametrize("early,later", [(4, 0), (1, 3), (4, 4)])
def test_cold_common_pool_excludes_cross_reader_collisions_in_both_directions(early, later):
    group, catalog = _group(data.COLD_BLOCK + 1, 5)
    catalog[f"k1v{later}"] = catalog[f"k0v{early}"]
    trials, counts = data.prepare(group, catalog, "cold-books")
    assert len(trials) == data.COLD_BLOCK
    assert counts["cross_reader_collision"] == 1
    assert len(trials[0].pool) == 40
    for trial in trials:
        assert trial.pool == trials[0].pool
        study._trial_inputs(trial, catalog, "native", 0)


def test_masking_is_work_specific_and_does_not_mutate_the_source():
    histories, catalog = _group(data.BLOCK, 18)
    masked = study.prepared_catalog(catalog, "masked")
    assert 0 < sum(not x["description"] for x in masked.values()) < len(catalog)
    assert all(x["description"] for x in catalog.values())
    assert masked == study.prepared_catalog(dict(reversed(catalog.items())), "masked")
    trials, _ = data.prepare(histories, catalog, "books")
    other, _ = data.prepare([
        (u, [(t, k, 6 - r) for t, k, r in events]) for u, events in histories
    ], catalog, "books")
    assert [t.pool for t in other] == [t.pool for t in trials]
    records, totals = study.evaluate(trials, catalog, "masked")
    result = study.summarize(records, totals, "books", 20)
    assert result["blocks"] == 1
    assert result["counts"]["targets"] == 8 * data.BLOCK
    assert result["counts"]["pool"] == 40 * data.BLOCK
    assert result["metrics"]["auc"]["readers"] == data.BLOCK
    assert result["metrics"]["hits"]["vs_v7"]["draws"] == 20
    with pytest.raises(ValueError, match="complete"):
        study.summarize(records[1:], totals, "books", 20)


def test_crossing_selection_cannot_reuse_earlier_readers(tmp_path, monkeypatch):
    monkeypatch.setattr(ranking, "_verify_release", lambda *_: None)
    (tmp_path / "Ratings.csv").write_text(
        "user,work,stars\n"
        + "".join(f"{u},b{i},9\n" for u in (17, 18, 48, 49) for i in range(u))
        + "".join(f"18,b{i},0\n" for i in range(25, 65))
    )
    (tmp_path / "Books.csv").write_text(
        "ISBN,Book-Title,Book-Author\n" + "".join(f"b{i},Story {i},Writer {i}\n" for i in range(65))
    )
    assert [len(r) for r in ranking.bookcrossing(tmp_path, "test")[0]] == [49]
    assert sorted(len(r) for r in ranking.bookcrossing(tmp_path, "test", shorter=True)[0]) == [18, 48]
    trials, books, sampling = data.load(tmp_path, "crossing", "test")
    assert not trials  # The two eligible readers do not fill a block.
    assert sampling["selected"] == 2
    assert set(books) == {f"b{i}" for i in range(48)}
    group, catalog = _group(data.BLOCK, 18, timed=False)
    monkeypatch.setattr(
        data, "bookcrossing", lambda *args, **kwargs: ([events for _, events in group], catalog)
    )
    trials, books, sampling = data.load(tmp_path, "crossing", "test")
    assert books == catalog and sampling["readers"] == data.BLOCK
    trial = trials[0]
    trial.target[0] = (None, trial.target[0][1], 4.5)
    assert 4.5 in study._trial_inputs(trial, catalog, "native", 0, timed=False)[2].values()
    with pytest.raises(ValueError, match="Amazon"):
        study._trial_inputs(trial, catalog, "native", 0)


def test_decision_requires_both_satisfaction_and_discovery_checks():
    def measure(delta, width=0.001):
        return {"readers": 999, "vs_v7": {"delta": delta, "draws": 2000, "ci95": [delta-width, delta+width]}}

    report = {
        "blocks": 250,
        "metrics": {
            "hits": measure(0.08), "low": measure(0.003), "net_hits": measure(0.077),
            "new_author_hits": measure(0.02), "filtered_high": measure(0.03),
            "auc": measure(0.0), "avoid_low_auc": measure(0.0),
        },
        "rates": {"hits": measure(0.0), "low": measure(0.0)},
    }
    assert study.decision(report, "books", "native")["status"] == "pass"
    assert study.decision(report, "books", "native", max_blocks=250)["role"] == "diagnostic"
    assert study.decision(report, "long", "native", max_blocks=256)["role"] == "diagnostic"
    assert study.decision(report, "kindle", "masked", max_blocks=250)["role"] == "diagnostic"
    assert study.decision(report, "kindle", "masked", max_blocks=256)["role"] == "safety"
    assert study.decision({}, "kindle", "history-controls", max_blocks=256) == {"role": "diagnostic"}
    report["metrics"]["auc"] = measure(-0.005)
    assert study.decision(report, "books", "native")["failed"] == ["preference"]
    assert study.decision(report, "long", "native")["status"] == "pass"
    report["metrics"]["low"] = measure(0.02)
    report["rates"]["low"] = measure(0.002)
    assert study.decision(report, "long", "native")["failed"] == ["low"]
    report["metrics"]["auc"]["vs_v7"]["draws"] = 0
    assert study.decision(report, "kindle", "native")["status"] == "insufficient support"
    assert study.decision(report, "kindle", "shuffled") == {"role": "diagnostic"}


def test_history_controls_keep_inventory_and_never_reuse_an_own_history():
    histories, catalog = _group(data.BLOCK, 18)
    trials, _ = data.prepare(histories, catalog, "books")
    peers = study._swap_block(trials, catalog, random.Random(42))
    assert sorted(t.history for t in peers) == sorted(t.history for t in trials)
    for own, other in zip(trials, peers, strict=True):
        assert own.history != other.history
        assert own.pool == other.pool and own.target == other.target
        study._trial_inputs(other, catalog, "native", 0)
    result = study.history_controls(trials, catalog, 20)
    assert result["blocks"] == 1 and result["skipped_blocks"] == 0
    for key in ("other_reader", "shuffled_stars"):
        assert result[key]["auc"]["readers"] == data.BLOCK
        assert result[key]["hits"]["vs_v7"]["draws"] == 20
        assert "new_author_hits" not in result[key]


@pytest.mark.parametrize("collision", ["same_day", "same_book"])
def test_incompatible_histories_cannot_be_used_as_controls(collision):
    histories, catalog = _group(data.BLOCK, 18)
    trials, _ = data.prepare(histories, catalog, "books")
    stamp, key, stars = trials[0].history[-1]
    if collision == "same_day":
        trials[0].history[-1] = (stamp + data.DAY_MS, key, stars)
    else:
        for trial in trials[1:]:
            catalog[trial.pool[-1]] = dict(catalog[key])
    assert study._swap_block(trials, catalog, random.Random(42)) == []
    with pytest.raises(ValueError, match="No complete groups"):
        study.history_controls(trials, catalog, 20)
    with pytest.raises(ValueError, match="complete inventory"):
        study.history_controls(trials[1:], catalog, 20)
