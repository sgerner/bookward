"""Historical star-rating replay must hide each target day's books."""

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
import sys

import numpy as np

SCRIPTS = Path(__file__).parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
from evaluate_ranking import read_time

spec = importlib.util.spec_from_file_location("evaluate_historical_ratings", SCRIPTS / "evaluate_historical_ratings.py")
historical = importlib.util.module_from_spec(spec)
spec.loader.exec_module(historical)


def test_replay_excludes_same_day_targets_from_history(monkeypatch):
    dates = ["2020-01-01", "2020-01-02", "2020-01-02"]
    records = [
        (read_time(date),
         {"id": i, "title": f"Book {i}", "author": "Writer", "rating": rating},
         np.array([1.0, float(i)], dtype=np.float32))
        for i, (date, rating) in enumerate(zip(dates, [2, 5, 1]))
    ]

    def scorer(history, vectors, query, query_vectors, **options):
        assert [item["id"] for item in history] == [0]
        assert [item["id"] for item in query] == [1, 2]
        return [{**item, "score": 50.0 + item["id"]} for item in query]

    def old_scorer(history, vectors, query, query_vectors):
        assert [item["id"] for item in history] == [0]
        return np.array([40.0, 41.0])

    monkeypatch.setattr(historical, "rank_candidates", scorer)
    monkeypatch.setattr(historical, "baseline", old_scorer)
    ratings, current, earlier, prior_mean, prior_median = historical.replay(records, min_history=1)
    np.testing.assert_array_equal(ratings, [2, 5, 1])
    assert np.isnan(current[0])
    np.testing.assert_array_equal(current[1:], [51.0, 52.0])
    np.testing.assert_array_equal(earlier[1:], [40.0, 41.0])
    np.testing.assert_array_equal(prior_mean[1:], [2.0, 2.0])
    np.testing.assert_array_equal(prior_median[1:], [2.0, 2.0])


def test_v6_holds_public_model_and_reference_until_release_and_reports_coverage(monkeypatch):
    dates = ["2017-09-17", "2017-09-18", "2017-09-19", "2017-09-20"]
    records = [
        (read_time(day), {
            "id": i, "title": f"Novel {i}", "author": f"Writer {i}", "rating": 4, "read_at": day,
        }, np.array([1.0, 0.0]))
        for i, day in enumerate(dates)
    ]
    observed = []
    reference = object()
    model = object()
    catalog = SimpleNamespace(
        match=lambda item: object() if item["id"] in {2, 3} else None
    )

    def score(
        history, vectors, query, query_vectors, *, book_reference, exact_words,
        semantic_interests, reader_model, open_catalog, reader_interests, calibrated_topics,
    ):
        assert exact_words and not semantic_interests
        assert reader_interests
        assert not calibrated_topics
        assert open_catalog is catalog
        assert all("rating" in row and "read_at" in row for row in history)
        assert all("rating" not in row and "read_at" not in row for row in query)
        observed.append((book_reference, reader_model))
        result = []
        for row in query:
            scored = {**row, "score": 50, "reader_interest": {"points": 1, "catalog": True}}
            if book_reference is not None:
                scored["book_reference"] = {
                    "match": "work", "points": 1, "v5_points": 0.5,
                }
            result.append(scored)
        return result

    monkeypatch.setattr(historical, "rank_candidates", score)
    coverage = {}
    historical.replay(
        records, min_history=1, book_reference=reference, exact_words=True,
        reader_model=model, open_catalog=catalog, policy="v6", coverage=coverage, retrospective_catalog=True,
    )
    assert observed == [(None, None), (None, None), (reference, model)]
    assert coverage["book_reference_work_match"].tolist() == [False, False, False, True]
    assert coverage["reader_model_adjustment"].tolist() == [False, False, False, True]
    assert coverage["open_catalog_work_match"].tolist() == [False, False, True, True]
    assert coverage["reader_interest_adjustment"].tolist() == [False, True, True, True]
    assert coverage["reader_interest_catalog_evidence"].tolist() == [False, True, True, True]


def test_v7_calibrates_topics_only_for_exact_local_words(monkeypatch):
    records = [
        (read_time(day), {
            "id": i, "title": f"Novel {i}", "author": f"Writer {i}", "rating": 4, "read_at": day,
        }, np.array([1.0, 0.0]))
        for i, day in enumerate(("2017-09-17", "2017-09-18", "2017-09-19", "2017-09-20"))
    ]
    reference, model, catalog = object(), object(), SimpleNamespace(match=lambda _item: None)
    observed = []

    def score(
        history, vectors, query, query_vectors, *, book_reference, exact_words,
        semantic_interests, reader_model, open_catalog, reader_interests, calibrated_topics,
    ):
        observed.append((book_reference, reader_model, open_catalog, calibrated_topics))
        return [{**row, "score": 50} for row in query]

    monkeypatch.setattr(historical, "rank_candidates", score)
    for exact_words, semantic_interests, expected in (
        (True, False, True),
        (False, True, False),
        (True, True, False),
    ):
        observed.clear()
        historical.replay(
            records, min_history=1, book_reference=reference, reader_model=model,
            open_catalog=catalog, exact_words=exact_words,
            semantic_interests=semantic_interests, policy="v7", retrospective_catalog=True,
        )
        assert [entry[3] for entry in observed] == [expected] * 3
        assert observed == [
            (None, None, catalog, expected),
            (None, None, catalog, expected),
            (reference, model, catalog, expected),
        ]


def test_v8_confidence_is_local_only_and_keeps_resource_release_gates(monkeypatch):
    records = [
        (read_time(day), {
            "id": i, "title": f"Novel {i}", "author": f"Writer {i}", "rating": 4, "read_at": day,
        }, np.array([1.0, 0.0]))
        for i, day in enumerate(("2017-09-17", "2017-09-18", "2017-09-19", "2017-09-20"))
    ]
    reference, model, catalog = object(), object(), SimpleNamespace(match=lambda _item: None)
    observed = []

    def score(history, vectors, query, query_vectors, **options):
        observed.append((options, options["book_reference"], options["reader_model"], options["open_catalog"]))
        return [{**row, "score": 50} for row in query]

    monkeypatch.setattr(historical, "rank_candidates", score)
    for exact_words, semantic_interests, calibrated, threshold in (
        (True, False, True, historical.LOCAL_CONFIDENCE_MIN_RATINGS),
        (False, True, False, None),
        (True, True, False, None),
    ):
        observed.clear()
        historical.replay(
            records, min_history=1, book_reference=reference, reader_model=model,
            open_catalog=catalog, exact_words=exact_words,
            semantic_interests=semantic_interests, policy="v8", retrospective_catalog=True,
        )
        assert [entry[0]["calibrated_topics"] for entry in observed] == [calibrated] * 3
        assert [entry[0]["min_personal_ratings"] for entry in observed] == [threshold] * 3
        assert [(entry[1], entry[2], entry[3]) for entry in observed] == [
            (None, None, catalog),
            (None, None, catalog),
            (reference, model, catalog),
        ]


def test_catalog_transfer_before_build_is_explicit(monkeypatch):
    records = [
        (read_time(day), {"id": i, "title": f"Novel {i}", "author": f"Writer {i}", "rating": 4},
         np.array([1.0, 0.0]))
        for i, day in enumerate(("2020-01-01", "2026-12-25", "2026-12-26", "2026-12-27"))
    ]
    catalog = SimpleNamespace(match=lambda item: None)
    seen = []

    def score(history, vectors, query, query_vectors, **options):
        seen.append(options["open_catalog"])
        return [{**row, "score": 50} for row in query]

    monkeypatch.setattr(historical, "rank_candidates", score)
    coverage = {}
    historical.replay(records, min_history=1, policy="v6", open_catalog=catalog, coverage=coverage)
    assert seen == [None, None, catalog]
    assert coverage["catalog_available"].tolist() == [False, False, False, True]


def test_v5_policy_keeps_new_local_ranker_features_disabled(monkeypatch):
    records = [
        (read_time(day), {"id": i, "title": f"Novel {i}", "author": f"Writer {i}", "rating": 4}, np.array([1.0, 0.0]))
        for i, day in enumerate(("2020-01-01", "2020-01-02", "2020-01-03"))
    ]
    observed = []

    def score(history, vectors, query, query_vectors, **options):
        observed.append(options)
        return [{**row, "score": 50} for row in query]

    monkeypatch.setattr(historical, "rank_candidates", score)
    historical.replay(
        records, min_history=1, policy="v5", reader_model=object(), open_catalog=object(),
    )

    assert observed
    assert all("reader_model" not in options for options in observed)
    assert all("open_catalog" not in options for options in observed)
    assert all("reader_interests" not in options for options in observed)
    assert all("calibrated_topics" not in options for options in observed)


def test_cli_v5_keeps_its_reference_without_loading_v6_resources(monkeypatch, capsys):
    reference = object()
    captured = {}
    monkeypatch.setattr(sys, "argv", ["evaluate_historical_ratings.py", "snapshot.json", "--policy", "v5"])
    monkeypatch.setattr(historical, "load_corpus", lambda _path: {"offline": True})
    monkeypatch.setattr(
        historical, "prepare",
        lambda data, backend, model, min_history: ([], ("ollama", "cached-model"), {}),
    )
    monkeypatch.setattr(historical, "configured_book_reference", lambda: reference)
    monkeypatch.setattr(
        historical, "configured_reader_model",
        lambda: (_ for _ in ()).throw(AssertionError("v5 must not load the reader model")),
    )
    monkeypatch.setattr(
        historical, "configured_open_catalog",
        lambda: (_ for _ in ()).throw(AssertionError("v5 must not load the Open Library catalog")),
    )
    monkeypatch.setattr(historical, "uses_local_words", lambda *_pair: False)
    monkeypatch.setattr(historical, "uses_semantic_model", lambda *_pair: False)

    def evaluate(records, **options):
        captured.update(options)
        return {"policy": options["policy"]}

    monkeypatch.setattr(historical, "evaluate", evaluate)
    historical.main()

    assert json.loads(capsys.readouterr().out) == {"backend": "ollama", "model": "cached-model", "works": 0, "excluded": {}, "policy": "v5"}
    assert captured["policy"] == "v5"
    assert captured["book_reference"] is reference
    assert "reader_model" not in captured
    assert "open_catalog" not in captured


def test_cli_without_public_resources_never_loads_them(monkeypatch, capsys):
    captured = {}
    monkeypatch.setattr(
        sys, "argv",
        ["evaluate_historical_ratings.py", "snapshot.json", "--policy", "v6", "--without-community-ratings"],
    )
    monkeypatch.setattr(historical, "load_corpus", lambda _path: {"offline": True})
    monkeypatch.setattr(
        historical, "prepare",
        lambda data, backend, model, min_history: ([], ("ollama", "cached-model"), {}),
    )
    for name in ("configured_book_reference", "configured_reader_model", "configured_open_catalog"):
        monkeypatch.setattr(
            historical, name,
            lambda: (_ for _ in ()).throw(AssertionError("disabled public resource was loaded")),
        )
    monkeypatch.setattr(historical, "uses_local_words", lambda *_pair: False)
    monkeypatch.setattr(historical, "uses_semantic_model", lambda *_pair: False)
    monkeypatch.setattr(
        historical,
        "evaluate",
        lambda records, **options: captured.update(options) or {"policy": options["policy"]},
    )

    historical.main()

    assert json.loads(capsys.readouterr().out)["policy"] == "v6"
    assert captured["book_reference"] is None
    assert captured["reader_model"] is None
    assert captured["open_catalog"] is None


def test_cli_defaults_to_v10_and_loads_the_same_resources_as_v6(monkeypatch, capsys):
    reference, model, catalog = object(), object(), object()
    captured = {}
    monkeypatch.setattr(sys, "argv", ["evaluate_historical_ratings.py", "snapshot.json"])
    monkeypatch.setattr(historical, "load_corpus", lambda _path: {"offline": True})
    monkeypatch.setattr(
        historical, "prepare",
        lambda data, backend, model, min_history: ([], ("local", "hashing-768"), {}),
    )
    monkeypatch.setattr(historical, "configured_book_reference", lambda: reference)
    monkeypatch.setattr(historical, "configured_reader_model", lambda: model)
    monkeypatch.setattr(historical, "configured_open_catalog", lambda: catalog)
    monkeypatch.setattr(historical, "uses_local_words", lambda *_pair: True)
    monkeypatch.setattr(historical, "uses_semantic_model", lambda *_pair: False)
    monkeypatch.setattr(
        historical,
        "evaluate",
        lambda records, **options: captured.update(options) or {"policy": options["policy"]},
    )

    historical.main()

    assert json.loads(capsys.readouterr().out)["policy"] == "v10"
    assert captured["policy"] == "v10"
    assert captured["reader_model"] is model
    assert captured["open_catalog"] is catalog
    assert captured["exact_words"] is True
    assert captured["semantic_interests"] is False
    assert captured["embedding_pair"] == ("local", "hashing-768")


def test_historical_short_semantic_uses_only_the_studied_vectors(monkeypatch):
    records = [
        (read_time(day), {"id": i, "title": f"Book {i}", "author": f"Writer {i}", "rating": 4},
         np.array([1.0, 0.0]))
        for i, day in enumerate(("2021-01-01", "2021-01-02", "2021-01-03", "2021-01-04"))
    ]
    seen = []

    def score(history, vectors, query, query_vectors, **options):
        seen.append(options.get("short_semantic_history", False))
        return [{**row, "score": 50} for row in query]

    monkeypatch.setattr(historical, "rank_candidates", score)
    model = "BAAI/bge-small-en-v1.5"
    for policy, backend, name, enabled in (
        ("v10", "fastembed", model, True),
        ("v9", "fastembed", model, True),
        ("v9", "ollama", model, False),
        ("v9", "fastembed", "other", False),
        ("v8", "fastembed", model, False),
    ):
        seen.clear()
        historical.replay(
            records, min_history=1, policy=policy, semantic_interests=True, embedding_pair=(backend, name)
        )
        assert seen == [enabled] * 3


def test_local_confirmation_observes_the_version_and_catalog_release_day(monkeypatch):
    records = [
        (read_time(day), {"id": i, "title": f"Book {i}", "author": f"Writer {i}", "rating": 4},
         np.array([1.0, 0.0]))
        for i, day in enumerate(("2026-12-21", "2026-12-22", "2026-12-23", "2026-12-24",
                                 "2026-12-25", "2026-12-26", "2026-12-27", "2026-12-28"))
    ]
    limits = []

    def score(history, vectors, query, query_vectors, **options):
        limits.append(options.get("short_local_history_through"))
        return [{**row, "score": 50} for row in query]

    monkeypatch.setattr(historical, "rank_candidates", score)
    for version, library, expected in (("v10", object(), 6), ("v9", object(), None), ("v10", None, None)):
        limits.clear()
        coverage = {key: np.zeros(len(records), dtype=bool) for key in historical.COVERAGE_METRICS}
        historical.replay(
            records, min_history=4, policy=version, exact_words=True,
            book_reference=object(), reader_model=object(), coverage=coverage,
            open_catalog=SimpleNamespace(match=lambda _: None, library=library),
        )
        assert limits == [None, None, expected, expected]
        assert list(np.flatnonzero(coverage["short_local_history_in_range"])) == ([6] if expected else [])


def test_star_metrics_preserve_five_point_error():
    result = historical.metrics(np.array([1.0, 3.0, 5.0]), np.array([2.0, 3.0, 4.0]))
    assert result["mae_stars"] == 2 / 3
    assert result["rmse_stars"] == np.sqrt(2 / 3)
    assert result["spearman"] == 1.0


def test_raw_ranking_metrics_are_independent_of_negative_star_calibration(monkeypatch):
    ratings = np.array([5, 1, 4, 2, 5, 1, 4, 2, 5, 1], dtype=float)
    raw_scores = np.array([90, 10, 80, 20, 90, 10, 80, 20, 90, 10], dtype=float)
    records = [
        (read_time(f"2020-01-{day:02d}"), {"id": day, "rating": rating}, np.array([1.0]))
        for day, rating in enumerate(ratings, start=1)
    ]

    monkeypatch.setattr(
        historical,
        "replay",
        lambda _records, **options: (
            ratings,
            raw_scores,
            raw_scores,
            np.full(len(ratings), 3.0),
            np.full(len(ratings), 3.0),
        ),
    )
    # A deliberately bad calibration reverses the ordering. It may affect
    # legacy calibrated metrics, but must not rewrite the raw-ranker report.
    monkeypatch.setattr(
        historical,
        "fit_calibrator",
        lambda _scores, _ratings, _method: lambda values: -np.asarray(values),
    )

    result = historical.evaluate(records, open_catalog=SimpleNamespace(library=object()))
    assert result["policy"] == "v10"
    assert result["local_features"]["catalog_available_targets"] == 0
    assert not result["local_features"]["open_catalog"]
    assert not result["local_features"]["calibrated_topics"]
    assert "v10" in result["score_definitions"]["current"]
    assert result["local_features"]["personal_confidence_min_ratings"] is None
    assert "exact local word matching" in result["score_definitions"]["current"]
    assert result["open_catalog_sha256"] is None and result["library_subjects_sha256"] is None
    assert result["coverage"]["all_scored"]["scored_targets"] == len(records)
    assert result["coverage"]["test"]["reader_model_adjustment"]["fraction"] == 0.0
    assert result["validation"]["models"]["current"]["linear"]["auc_four_or_five_stars"] == 0.0
    assert result["raw_ranking"]["validation"]["current"][
        "auc_four_or_five_vs_one_to_three"
    ] == 1.0
    assert result["raw_ranking"]["test"]["current"][
        "auc_four_or_five_vs_one_to_three"
    ] == 1.0


def test_raw_ranking_ties_are_stable_and_single_class_auc_is_undefined():
    tied = historical.raw_ranking_metrics(
        np.array([5, 1, 4, 2], dtype=float),
        np.ones(4, dtype=float),
    )
    assert tied["auc_four_or_five_vs_one_to_three"] == 0.5
    assert tied["auc_one_or_two_vs_three_to_five"] == 0.5
    assert tied["auc_high_vs_low_excluding_neutral"] == 0.5
    assert tied["high_4_or_5_count"] == 2
    assert tied["low_1_or_2_count"] == 2
    assert [cohort["mean_rating"] for cohort in tied["score_deciles"][:4]] == [5, 1, 4, 2]
    assert [(cohort["score_min"], cohort["score_max"]) for cohort in tied["score_deciles"][:4]] == [(1.0, 1.0)] * 4
    assert all(cohort["count"] == 0 for cohort in tied["score_deciles"][4:])
    assert all(cohort["score_min"] is None and cohort["score_max"] is None for cohort in tied["score_deciles"][4:])

    single_class = historical.raw_ranking_metrics(
        np.array([4, 5, 5], dtype=float),
        np.array([1, 2, 3], dtype=float),
    )
    assert single_class["auc_four_or_five_vs_one_to_three"] is None
    assert single_class["auc_one_or_two_vs_three_to_five"] is None
    assert single_class["auc_high_vs_low_excluding_neutral"] is None


def test_neutral_excluded_auc_ignores_three_star_scores_and_is_undefined_for_neutral_only():
    mixed = historical.raw_ranking_metrics(
        np.array([5, 1, 3], dtype=float),
        np.array([2, 1, 100], dtype=float),
    )
    assert mixed["auc_four_or_five_vs_one_to_three"] == 0.5
    assert mixed["auc_high_vs_low_excluding_neutral"] == 1.0
    assert mixed["high_4_or_5_count"] == 1
    assert mixed["low_1_or_2_count"] == 1

    neutral_only = historical.raw_ranking_metrics(
        np.array([3, 3], dtype=float),
        np.array([90, 10], dtype=float),
    )
    assert neutral_only["auc_high_vs_low_excluding_neutral"] is None
    assert neutral_only["high_4_or_5_count"] == 0
    assert neutral_only["low_1_or_2_count"] == 0


def test_whole_day_split_keeps_boundary_day_together():
    dates = ["2020-01-01"] * 6 + ["2020-01-02"] * 7 + ["2020-01-03"] * 4 + ["2020-01-04"] * 3
    records = [(read_time(date), {"id": i}, None) for i, date in enumerate(dates)]
    _, cuts = historical.whole_day_cuts(records)
    assert cuts == [13, 17]


def test_fractional_and_sub_one_star_ratings_clamp_dcg_gains_and_map_polar_cohorts():
    ratings = np.array([0.25, 0.5, 0.75, 2.25, 2.5, 3.0, 3.5, 3.75, 4.75], dtype=float)
    scores = np.array([5, 10, 15, 25, 30, 50, 75, 80, 95], dtype=float)

    raw = historical.raw_ranking_metrics(ratings, scores)
    assert raw["graded_ndcg_at_20"] == 1.0
    assert raw["high_4_or_5_count"] == 3  # 3.5, 3.75, 4.75
    assert raw["low_1_or_2_count"] == 5  # 0.25, 0.5, 0.75, 2.25, 2.5
    assert raw["auc_high_vs_low_excluding_neutral"] == 1.0

    # Putting sub-1-star dislikes at the top must never exceed [0, 1] or produce negative gains.
    reversed_raw = historical.raw_ranking_metrics(ratings, scores[::-1])
    assert 0.0 <= reversed_raw["graded_ndcg_at_20"] <= 1.0

    calibrated = historical.metrics(ratings, scores / 20.0)
    assert 0.0 <= calibrated["graded_ndcg_at_20"] <= 1.0
    assert calibrated["auc_four_or_five_stars"] == 1.0
