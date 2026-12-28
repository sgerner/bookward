"""Guard the public benchmark against target leakage and pooled-reader metrics."""

import csv
import gzip
from hashlib import sha256
import json
from pathlib import Path
import random
import sys
from types import SimpleNamespace

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import evaluate_reader_ranking as study
import goodbooks_data


def _fixture():
    catalog = {
        str(i): {
            "title": f"Original Work {i}", "author": f"Writer {i}",
            "description": "A public synopsis", "genres": ["Mystery"],
        } for i in range(33)
    }
    history = [((100 + i) * study.DAY_MS, str(i), i % 5 + 1) for i in range(33)]
    return catalog, history


def test_reader_splits_are_disjoint_and_reproducible(monkeypatch):
    for bucket, name in (
        (0, "development"), (15, "development"), (16, "train"), (50, "train"),
        (51, "validation"), (66, "validation"), (67, "train"), (101, "train"),
        (102, "test"), (152, "test"), (153, "train"), (255, "train"),
    ):
        monkeypatch.setattr(goodbooks_data, "reader_key", lambda _, i=bucket: bytes([i]))
        assert goodbooks_data.partition("reader") == name


def test_bookcrossing_uses_explicit_ratings_and_no_other_user_data(monkeypatch, tmp_path):
    books = tmp_path / "Books.csv"
    ratings = tmp_path / "Ratings.csv"
    books.write_text("ISBN,Book-Title,Book-Author\n" + "".join(
        f"{i},Title {i},Writer {i}\n" for i in range(51)
    ))

    def load(stars):
        ratings.write_text("User-ID,ISBN,Book-Rating\n" + "".join(
            f"{reader},{i},{rating}\n" for reader in ("a", "b")
            for i, rating in enumerate(stars)
        ))
        for path in (books, ratings):
            monkeypatch.setitem(study.BOOKCROSSING_DIGESTS, path.name, sha256(path.read_bytes()).hexdigest())
        return study.bookcrossing(tmp_path, "test")

    histories, catalog = load([*range(1, 11)] * 5 + [0])
    assert len(histories) == 2 and all(len(h) == 50 for h in histories)
    assert all(stamp is None and stars == (int(key) % 10 + 1) / 2 for stamp, key, stars in histories[0])
    assert "50" not in catalog
    assert catalog["0"] == {"title": "Title 0", "author": "Writer 0", "description": "", "genres": []}
    order = [[k for _, k, _ in h] for h in histories]
    assert order[0] != order[1]
    relabeled, _ = load([1] * 50 + [0])
    assert [[k for _, k, _ in h] for h in relabeled] == order
    assert load([1] * 48 + [0] * 3)[0] == []
    with pytest.raises(ValueError, match="reserved"):
        study.bookcrossing(tmp_path, "development")
    ratings.write_text("different release")
    with pytest.raises(ValueError, match="Ratings.csv"):
        study.bookcrossing(tmp_path, "test")


def test_amazon_confirmation_excludes_every_eligible_reader_in_the_filtered_release(tmp_path, monkeypatch):
    monkeypatch.setattr(study, "_verify_release", lambda *_: None)
    (tmp_path / "0core").mkdir()
    previous = {"earlier": 49, "sparse": 48}
    new = {"earlier": 70, "sparse": 49, "absent": 53, "short": 48}
    for release, sizes in (("Books.csv.gz", previous), (study.AMAZON_UNFILTERED, new)):
        with gzip.open(tmp_path / release, "wt", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["user_id", "parent_asin", "rating", "timestamp"])
            for reader, count in sizes.items():
                for day in reversed(range(count)):
                    writer.writerow([reader, f"{reader}-{day}", 4, day * study.DAY_MS])
    with gzip.open(tmp_path / "meta_Books.jsonl.gz", "wt") as handle:
        for reader in new:
            handle.write(f'{{"title":"{reader}","author":{{"name":"Writer"}},"parent_asin":"{reader}-0"}}\n')
    histories, catalog = study.amazon(tmp_path, "test", confirmation=True)
    assert sorted(map(len, histories)) == [49, 53]
    assert {h[0][1] for h in histories} == set(catalog) == {"absent-0", "sparse-0"}


def test_kindle_uses_prior_inventory_and_new_readers_only(tmp_path, monkeypatch):
    monkeypatch.setattr(study, "_verify_release", lambda *_: None)
    (tmp_path / "0core").mkdir()
    cutoff = 1640995200000

    def reviews(path, rows):
        with gzip.open(tmp_path / path, "wt", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["user_id", "parent_asin", "rating", "timestamp"])
            writer.writerows(rows)

    reviews("Books.csv.gz", [("filtered", i, 5, i) for i in range(49)])
    reviews(study.AMAZON_UNFILTERED, [("raw", i, 5, i) for i in range(49)])
    with gzip.open(tmp_path / "meta_Kindle_Store.jsonl.gz", "wt") as handle:
        for i in range(151):
            handle.write(json.dumps({
                "parent_asin": str(i), "title": f"Work {i}", "author": {"name": f"Writer {i}"},
            }) + "\n")

    def sample(stars):
        # Inventory contains 120 unseen titles and all 30 past reads.
        # Title 150 has no review until after the cutoff.
        rows = [("inventory", i, stars, cutoff - 100) for i in range(150)]
        for reader in ("raw", "filtered", "fresh"):
            rows.extend((reader, i, 4, cutoff - 30 + i) for i in range(30))
            rows.append((reader, 150, stars, cutoff + 1))
            rows.extend((reader, i, stars, cutoff + 2 * (i - 30)) for i in range(30, 54))
        reviews("0core/Kindle_Store.csv.gz", rows)
        samples, pools, catalog = study.kindle(tmp_path, 100)
        assert len(samples) == len(pools) == 1
        history, target = samples[0]
        assert [k for _, k, _ in history] == list(map(str, range(5, 30)))
        assert {k for _, k, _ in target} == set(map(str, range(30, 54)))
        assert set(pools[0]) == set(map(str, range(30, 150)))
        result = study.mixed_ranking(samples, catalog, study.LocalHashingEmbedder(), True, 0, audit=True, pools=pools)
        assert result["readers"] == 1
        assert result["metrics"]["list_size"]["shuffled"] == 8
        return pools

    assert sample(1) == sample(5)
    samples, pools, catalog = study.kindle(tmp_path, 100, pool_size=48)
    assert len(set(pools[0])) == 48
    assert set(map(str, range(30, 54))) <= set(pools[0]) <= set(map(str, range(30, 150)))
    with pytest.raises(ValueError, match="one complete candidate pool"):
        study.mixed_ranking(samples, catalog, study.LocalHashingEmbedder(), True, 0, pools=pools)
    result = study.mixed_ranking(
        samples, catalog, study.LocalHashingEmbedder(), True, 0, audit=True, pools=pools, pool_size=48,
    )
    assert result["pool"] == 48
    assert result["metrics"]["hits_4plus"]["combined"] <= 8


def test_mixed_pool_size_requires_unjudged_books_and_a_mixed_task(monkeypatch, capsys):
    for options in (["--pool-size", "24", "--discovery"], ["--pool-size", "1000"]):
        monkeypatch.setattr(sys, "argv", ["study", "amazon", ".", *options])
        with pytest.raises(SystemExit) as exit_info:
            study.main()
        assert exit_info.value.code == 2
        assert "--pool-size must exceed" in capsys.readouterr().err


def test_long_histories_use_later_targets_and_keep_the_recent_comparison_paired(tmp_path, monkeypatch):
    monkeypatch.setattr(study, "_verify_release", lambda *_: None)
    monkeypatch.setattr(study, "amazon_phase", lambda _: "test")
    with (
        gzip.open(tmp_path / "Books.csv.gz", "wt", newline="") as ratings,
        gzip.open(tmp_path / "meta_Books.jsonl.gz", "wt") as books,
    ):
        writer = csv.writer(ratings)
        writer.writerow(["user_id", "parent_asin", "rating", "timestamp"])
        for reader in range(5):
            for day in reversed(range(274)):
                key = f"{reader}-{day}"
                writer.writerow([reader, key, (day % 5) + 1, (day + 1) * study.DAY_MS])
                books.write(json.dumps({
                    "parent_asin": key, "title": f"Book {key}", "author": {"name": f"Author {day % 250}"},
                }) + "\n")
    prefix, earlier = study.amazon(tmp_path, "test")
    assert all(len(h) == 240 for h in prefix)
    histories, catalog = study.amazon(tmp_path, "test", long_history=True)
    samples = list(study.cases(histories, catalog, 250, 5, since=1))
    assert len(samples) == 5
    assert all(k not in earlier for _, targets in samples for _, k, _ in targets)
    observed = []
    original = study.prepare_read_profile

    def inspect(rated, *args, **kwargs):
        observed.append([r["title"] for r in rated])
        return original(rated, *args, **kwargs)

    monkeypatch.setattr(study, "prepare_read_profile", inspect)
    report = study.mixed_ranking(samples, catalog, study.LocalHashingEmbedder(), True, 0, long_history=True)
    assert len(observed) == 10
    for history, recent in zip(observed[::2], observed[1::2], strict=True):
        assert len(history) == 250 and history[-25:] == recent
    assert report["metrics"]["list_size"]["recent25"] == 8
    assert report["metrics"]["auc_4plus_rated_only"]["readers"] == 5
    # Every author appeared in the distant past. Filter eligibility must
    # use that history even when the scorer sees just the last 25 books.
    for arm in ("v4", "recent25", "combined"):
        assert report["metrics"]["new_authors_filter_list_size"][arm] == 0


def test_goodbooks_tags_preserve_multiword_subjects_and_deduplicate_aliases(monkeypatch, tmp_path):
    (tmp_path / "tags.csv").write_text(
        "tag_id,tag_name\n1,science-fiction\n2,sci-fi\n3,historical-fiction\n"
        "4,time-travel\n5,favorites\n6,5-stars\n7,currently-reading\n8,biography\n"
    )
    (tmp_path / "book_tags.csv").write_text(
        "goodreads_book_id,tag_id,count\n" + "".join(f"99,{i},1\n" for i in range(1, 8)) + "99,8,-1\n"
    )
    monkeypatch.setattr(goodbooks_data, "verify_file", lambda path, name: path / name)
    assert goodbooks_data.edition_topics(tmp_path) == {
        "99": ["science fiction", "historical fiction", "time travel"]
    }


def test_retrieval_scores_known_outcomes_only_and_keeps_new_authors_separate():
    picks = [
        {"title": title, "author": author}
        for title, author in [
            ("Unobserved", "Unknown Person"), ("Dune", "Frank Herbert"),
            ("The Hobbit", "J.R.R. Tolkien"), ("Emma", "Jane Austen"),
        ]
    ]
    outcomes = {
        study.book_identity(item["title"], item["author"]): rating
        for item, rating in zip(picks[1:], [5, 4, 2], strict=True)
    }
    assert study.retrieval_metrics(picks, outcomes, {"frank herbert"}) == {
        "hits_4plus": 2, "hits_1_2": 1, "hits_4plus_new_author": 1, "any_4plus": 1,
        "reciprocal_rank_4plus": 0.5, "list_size": 4,
    }


def test_retrieval_sees_no_targets_and_charges_for_abstention(monkeypatch):
    catalog, history = _fixture()
    samples = list(study.cases([history], catalog, 5, 1))
    report = study.retrieve(samples, catalog, False, 0)
    assert report["metrics"]["list_size"]["personal"] == 0
    assert report["metrics"]["list_size"]["popular"] == study.PICK_LIMIT
    assert report["metrics"]["hits_4plus"]["personal"] == 0
    assert report["target_coverage"] == {
        "total": 24, "in_reference": 0, "liked": 9, "liked_in_reference": 0,
        "readers_with_liked_match": 0,
    }
    assert report["readers_with_picks"] == 0 and report["when_supported"] == {}
    assert report["exposure"]["personal"] == {"distinct_works": 0, "share_from_top20": None}
    assert report["exposure"]["popular"] == {"distinct_works": study.PICK_LIMIT, "share_from_top20": 1}

    def inspect(profile, reference, *, eligible, limit):
        assert profile.size == 5
        assert all(not eligible(catalog[str(i)]) for i in range(5))
        assert all(eligible(catalog[str(i)]) for i in range(5, 29))
        return [catalog["9"]]

    monkeypatch.setattr(study, "suggest_books", inspect)
    report = study.retrieve(samples, catalog, False, 16)
    assert report["when_supported"] == report["metrics"]
    assert report["readers_with_picks"] == 1
    assert report["exposure"]["personal"] == {"distinct_works": 1, "share_from_top20": 1}
    metrics = report["metrics"]
    assert metrics["hits_4plus"]["vs_popular"]["ci95"] == [1, 1]
    assert metrics["hits_4plus_new_author"]["personal"] == 1


def test_cross_catalog_retrieval_counts_unreachable_favorites_and_abstentions():
    catalog, history = _fixture()
    catalog["9"].update(title="Dune", author="Frank Herbert")
    catalog["5"].update(title="Emma", author="Jane Austen")
    samples = list(study.cases([history], catalog, 5, 1))
    report = study.retrieve(samples, catalog, False, 0)
    assert report["readers"] == 1 and report["readers_with_picks"] == 0
    assert report["target_coverage"] == {
        "total": 24, "in_reference": 2, "liked": 9, "liked_in_reference": 1,
        "readers_with_liked_match": 1,
    }


def test_dense_ease_scores_use_training_columns_and_prior_works_only(monkeypatch):
    import build_book_reference as builder

    keys = ["one", "two", "three"]
    reference = SimpleNamespace(
        books=[SimpleNamespace(identity=key) for key in keys],
        works={key: i for i, key in enumerate(keys)},
        counts=np.array([2, 2, 1]),
    )
    votes = np.array([[9, 1, 4], [9, 2, 5], [8, 1, 3], [8, 2, 2], [8, 3, 4]])
    monkeypatch.setattr(study, "load_book_reference", lambda: reference)
    monkeypatch.setattr(builder, "reference_data", lambda _: ([[None, None, k] for k in keys], votes))
    coefficients = study.full_ease(None)
    assert coefficients.shape == (3, 3)
    profile = SimpleNamespace(
        history_identities=["absent", "three", "one", "two"],
        rating_values=np.array([5, 2, 4, 3]),
    )
    np.testing.assert_allclose(
        study.ease_scores(profile, reference, coefficients), coefficients[0] + 0.35 * coefficients[1],
    )
    profile.rating_values = np.array([5, 2, 2, 1])
    np.testing.assert_array_equal(study.ease_scores(profile, reference, coefficients), reference.counts)
    keys.reverse()
    with pytest.raises(ValueError, match="training catalog"):
        study.full_ease(None)


def test_distinct_works_randomized_ties_and_hidden_outcomes():
    catalog, history = _fixture()
    catalog["5"] = {**catalog["0"], "title": "Original Work 0 (Unabridged)"}
    rated, hidden = next(study.cases([history], catalog, 5, 1))
    assert [r[1] for r in rated] == [str(i) for i in range(5)]
    assert {r[1] for r in hidden} == {str(i) for i in range(6, 30)}
    assert hidden != sorted(hidden)
    expected = study._rows(rated, hidden, catalog, True)
    changed = [(t, k, 6 - r) for t, k, r in hidden]
    assert study._rows(rated, changed, catalog, True) == expected
    assert all("rating" not in c and "read_at" not in c for c in expected[1])
    assert all("description" not in r and "genres" not in r for r in expected[0])
    assert all(not r["catalog_subjects"] for r in study._rows(rated, hidden, catalog, False)[0])


def test_similarity_pool_excludes_known_editions_and_hides_labels():
    catalog, history = _fixture()
    rated, hidden = next(study.cases([history], catalog, 5, 1))
    catalog["29"] = {**catalog["0"], "title": "Original Work 0 (Unabridged)"}
    catalog["30"] = {**catalog["8"], "title": "Original Work 8 (Unabridged)"}
    base = study._mixed_pool(rated, hidden, catalog, list(catalog), random.Random(221), extra=2)
    assert len(base) == 26
    assert set(base) == {str(i) for i in range(5, 29)} | {"31", "32"}
    changed = [(None, key, 6 - rating) for _, key, rating in hidden]
    assert base == study._mixed_pool(rated, changed, catalog, list(catalog), random.Random(221), extra=2)
    with pytest.raises(ValueError, match="Too few distinct works"):
        study._mixed_pool(rated, hidden, catalog, list(catalog), random.Random(221))


def test_similarity_benchmark_uses_only_favorites_and_no_unobserved_negatives(monkeypatch):
    catalog = {}
    samples = []
    for reader in range(8):
        entries = []
        for i in range(29):
            key = f"{reader:02d}-{i:02d}"
            catalog[key] = {
                "title": f"Sample {key}", "author": f"Writer {key}",
                "description": "", "genres": ["Fantasy"],
            }
            entries.append((None, key, 4 if i >= 4 else 1))
        samples.append((entries[:5], entries[5:]))

    library = object()
    monkeypatch.setattr(study, "load_open_catalog", lambda: library)

    def inspect(seeds, candidates, reference, *, catalog):
        assert catalog is library
        assert len(seeds) == 1 and seeds[0]["rating"] == 4
        assert len(candidates) == 120 and all("rating" not in c for c in candidates)
        return np.array([1.0, 2.0] + [0.0] * 118)

    monkeypatch.setattr(study, "local_similarities", inspect)
    result = study.mixed_ranking(samples, catalog, study.LocalHashingEmbedder(), True, 0, 1)
    assert result["readers"] == 8
    assert result["metrics"]["hits_1_2"]["combined"] == 0
    assert result["metrics"]["list_size"]["combined"] == 2
    assert result["metrics"]["list_size"]["unadjusted"] == 2
    assert result["metrics"]["list_size"]["cosine"] == 8
    assert result["metrics"]["auc_4plus_rated_only"]["readers"] == 0
    discovery = study.mixed_ranking(samples, catalog, study.LocalHashingEmbedder(), True, 0)
    assert discovery["seeds"] is None and discovery["readers"] == 8
    assert discovery["metrics"]["hits_1_2"]["v4"] == discovery["metrics"]["hits_1_2"]["combined"] == 0
    assert discovery["metrics"]["list_size"]["combined"] == 8
    assert discovery["metrics"]["auc_4plus_rated_only"]["readers"] == 0

    # A reader's first held-out day also applies to all 96 alternatives,
    # even if those titles are rated later by someone else.
    dated = [
        (rated, [((10 + i) * study.DAY_MS, key, r) for _, key, r in target])
        for i, (rated, target) in enumerate(samples)
    ]
    queries = []

    def prior(key, day):
        queries.append((key, day))
        return (5.0, 25)

    result = study.mixed_ranking(dated, catalog, study.LocalHashingEmbedder(), True, 0, proxy=prior)
    assert result.pop("catalog_proxy")["eligible_targets"] == 8 * 120
    assert result == discovery
    assert [day for _, day in queries] == [day for day in range(10, 18) for _ in range(120)]


def test_temporal_cutoff_uses_latest_window_and_never_splits_a_day():
    catalog, history = _fixture()
    since = 109 * study.DAY_MS
    rated, hidden = next(study.cases([history], catalog, 5, 1, since))
    assert max(t for t, _, _ in rated) < since == min(t for t, _, _ in hidden)
    assert not list(study.cases([history], catalog, 5, 1, since + 1))
    history[8] = (since, "8", 2)
    assert not list(study.cases([history], catalog, 5, 1, since))


@pytest.mark.parametrize("since", [None, 1])
def test_audit_readers_never_overlap_any_previous_history_group(since):
    histories, catalog = [], {}
    for i, length in enumerate([28, 48, 53, 130, 52, 125, 130]):
        events = []
        for j in range(length):
            key = f"{i}-{j}"
            catalog[key] = {"title": f"Book {key}", "author": f"Writer {i}"}
            events.append(((j + 1) * study.DAY_MS, key, j % 5 + 1))
        histories.append(events)
    # The first eligible reader differs for each of 1, 5, 25 and 100.
    for size in (1, 5, 25, 100):
        assert len(list(study.cases(histories, catalog, size, 1, since))) == 1
    actual = list(study.audit_cases(histories, catalog, 2, since, previous_limit=1))
    assert actual == list(study.cases(histories[4:], catalog, 25, 2, since))


def test_audit_preserves_books_and_labels_and_measures_history_groups_separately():
    samples, catalog = [], {}
    for reader, likes in enumerate([12, 13, 22, 23, 25, 25]):
        events = []
        for j in range(49):
            key = f"{reader}-{j}"
            catalog[key] = {
                "title": f"Fixture {key}", "author": f"Writer {reader} {j % (17 + reader)}",
                "genres": ["Mystery"], "description": "",
            }
            stars = (5 if j < likes else 2) if j < 25 else 5
            events.append((None, key, stars))
        samples.append((events[:25], events[25:]))
    rated, _ = study._rows(*samples[0], catalog, True)
    shuffled = study._shuffle_ratings(rated, random.Random(8181))
    assert shuffled != rated
    assert sorted(book["rating"] for book in shuffled) == sorted(book["rating"] for book in rated)
    assert all({**a, "rating": b["rating"]} == b for a, b in zip(rated, shuffled, strict=True))
    model = study.LocalHashingEmbedder()
    base = study.mixed_ranking(samples, catalog, model, True, 0)
    report = study.mixed_ranking(samples, catalog, model, True, 0, audit=True)
    assert base["pool"] == report["pool"] == 120
    only_one_unjudged = study.mixed_ranking(samples, catalog, model, True, 0, pool_size=25)
    assert only_one_unjudged["pool"] == 25
    assert only_one_unjudged["metrics"]["hits_4plus"]["combined"] >= 7
    assert {k: g["readers"] for k, g in report["cohorts"].items()} == {
        "likes_0_12": 1, "likes_13_22": 2, "likes_23_25": 3, "authors_1_17": 1, "authors_18_25": 5,
    }
    for name, measurement in base["metrics"].items():
        for k, value in measurement.items():
            assert report["metrics"][name][k] == value
    assert report["metrics"]["hits_1_2"]["shuffled"] == 0
    assert report["metrics"]["auc_4plus_rated_only"]["readers"] == 0


def test_qwen_uses_pinned_local_model_and_only_the_serving_text(monkeypatch):
    import evaluate_embedding_representations as embeddings

    catalog, _ = _fixture()
    calls = []
    digest = embeddings.QWEN_DIGEST

    async def embed(texts, model, expected_digest):
        assert (model, expected_digest) == (embeddings.QWEN_MODEL, embeddings.QWEN_DIGEST)
        calls.append(texts)
        return np.ones((len(texts), 2560)), {"digest": digest}

    monkeypatch.setattr(embeddings, "ollama_vectors", embed)
    reads = study._vectors(catalog, ["2", "1", "2"], query=False, model="qwen")
    candidates = study._vectors(catalog, ["2"], query=True, model="qwen")
    assert list(reads) == ["1", "2"]
    assert list(candidates) == ["2"]
    assert calls[0] == [study.document({"title": f"Original Work {i}", "author": f"Writer {i}", "rating": None})
                        for i in (1, 2)]
    assert calls[1] == [study.document(catalog["2"])]
    digest = "different"
    with pytest.raises(ValueError, match="Qwen model changed"):
        study._vectors(catalog, ["2"], query=True, model="qwen")


def test_reader_bootstrap_is_paired_and_skips_uninformative_auc_only():
    observations = [
        {
            k: {"auc": None if i == 2 else i * 0.2 + delta, "top": i / 5 + delta}
            for k, delta in (("v4", 0), ("local", 0.1), ("combined", 0.3))
        } for i in range(3)
    ]
    report = study.summarize(observations, 256)
    assert report == study.summarize(observations, 256)
    assert report["auc"]["readers"] == 2
    assert report["top"]["readers"] == 3
    assert report["auc"]["vs_v4"]["ci95"] == pytest.approx([0.3, 0.3])
    assert report["top"]["vs_local"]["ci95"] == pytest.approx([0.2, 0.2])


def test_end_to_end_replay_uses_equal_eligibility_and_a_balanced_target_pool():
    catalog, history = _fixture()
    samples = list(study.cases([history], catalog, 5, 1))
    report = study.evaluate(samples, catalog, study.LocalHashingEmbedder(), True, 0)
    assert report["readers"] == 1
    assert report["matches"] == {"none": 24}
    assert report["metrics"]["auc_4plus"]["readers"] == 1
    assert report["metrics"]["auc_4plus_no_reference"] == report["metrics"]["auc_4plus"]
    for data in report["metrics"].values():
        assert 0 <= data["combined"] <= 1
        assert data["combined"] == data["local"]
        assert np.isfinite(data["v4"])


@pytest.mark.parametrize("measure", [study.evaluate, study.mixed_ranking])
def test_confirmation_pairs_the_initial_embedding_policy_on_the_same_books(measure):
    class FixedModel:
        def embed(self, texts, batch_size):
            return np.tile([1, 0, 0], (len(texts), 1))

    catalog, samples = {}, []
    for topic in ("Botany", "Sailing", "Tennis", "Orchards", "Poetry", "Cinema"):
        events = []
        for i in range(29):
            key = f"{topic}-{i}"
            liked = i < 12
            catalog[key] = {
                "title": f"{topic if liked else 'Mystery'} {i}", "author": f"Author {key}",
                "genres": [], "description": "",
            }
            events.append((None, key, 5 if liked else 1))
        samples.append((events[:5], events[5:]))
    model = FixedModel()
    old = measure(samples, catalog, model, False, 0, semantic_interests=False)
    new = measure(samples, catalog, model, False, 0, compare_initial=True)
    for key, result in new["metrics"].items():
        if result["readers"]:
            assert result["initial"] == old["metrics"][key]["combined"]
            assert result["v4"] == old["metrics"][key]["v4"]
    auc = new["metrics"]["auc_4plus" if measure is study.evaluate else "auc_4plus_rated_only"]
    assert auc["vs_initial"]["increased"] == len(samples)


def test_proxy_excludes_the_first_held_out_day_future_votes_and_all_eligible_readers(tmp_path):
    catalog, history = _fixture()
    samples = list(study.cases([history], catalog, 5, 1))
    with gzip.open(tmp_path / "Books.csv.gz", "wt", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["user_id", "parent_asin", "rating", "timestamp"])
        for i in range(5):
            writer.writerow([f"early-{i}", "5", 5, 104 * study.DAY_MS])
            if i != 0:
                writer.writerow([f"early-{i}", "6", 5, 104 * study.DAY_MS])
            writer.writerow([f"early-{i}", "7", 1, 105 * study.DAY_MS])
            writer.writerow([f"early-{i}", "8", 1, 106 * study.DAY_MS])
        for i in range(study.AMAZON_MIN_REVIEWS):
            writer.writerow(["eligible", str(i), 1, 103 * study.DAY_MS])
    proxy = study.catalog_proxy(tmp_path, samples)
    assert proxy("5", 105) == (5, 5)
    assert proxy("6", 105) is None
    assert proxy("7", 105) is None
    assert proxy("7", 106) == (1, 5)
    assert proxy("8", 106) is None
    base = study.evaluate(samples, catalog, study.LocalHashingEmbedder(), True, 0)
    report = study.evaluate(samples, catalog, study.LocalHashingEmbedder(), True, 0, proxy)
    trial = report.pop("catalog_proxy")
    assert report == base
    assert trial["eligible_targets"] == 1
    assert trial["metrics"]["auc_4plus"]["combined"] == base["metrics"]["auc_4plus"]["combined"]
