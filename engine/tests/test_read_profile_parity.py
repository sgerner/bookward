"""Parity tests for separated ReadProfile preparation and vectorized ranking."""

from __future__ import annotations

import ast
import asyncio
import inspect
import json
import math
from collections.abc import Mapping, Sequence
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from afterword_engine import identity as identity_mod
from afterword_engine import ranking as ranking_mod
from afterword_engine import read_profile as read_profile_mod
from afterword_engine.config import settings
from afterword_engine.database import connect, initialize
from afterword_engine.embeddings import LocalHashingEmbedder
from afterword_engine.identity import (
    book_canonical_author_key,
    book_catalog_title_identity_key,
    book_identity,
    book_identity_and_author_key,
)
from afterword_engine.lexical import title_terms
from afterword_engine.publication_era_signal import fit_publication_era_signal
from afterword_engine.ranking import (
    format_era_explanation,
    rank_candidates,
    rank_candidates_with_profile,
)
from afterword_engine.read_dates import read_day as _read_day
from afterword_engine.read_profile import (
    ReadProfile,
    empty_read_profile,
    normalized_vector_matrix,
    prepare_read_profile,
    rehydrate_read_profile_rows,
)
from afterword_engine.scoring import cached_vectors, score_all
from afterword_engine.scoring_evidence import (
    load_scoring_batch,
    replay_scoring_batch,
    verify_scoring_batch_replay,
)


def _reference_rank_candidates(
    reads: Sequence[Mapping[str, Any]],
    read_vectors: Sequence[Sequence[float]],
    candidates: Sequence[Mapping[str, Any]],
    candidate_vectors: Sequence[Sequence[float]],
    *,
    exclude_candidate_identity: bool = False,
    publication_era: bool = True,
    exact_words: bool = False,
) -> list[dict[str, Any]]:
    """Unvectorized pre-ReadProfile reference ranker for exact parity verification."""
    if len(reads) != len(read_vectors) or len(candidates) != len(candidate_vectors):
        raise ValueError("items and embedding vectors must have equal lengths")
    if not candidates:
        return []
    if exact_words:
        # A full joint vocabulary is an independent oracle for the serving
        # path's much smaller history-only vocabulary and per-batch queries.
        from sklearn.feature_extraction.text import CountVectorizer
        from afterword_engine.scoring import document
        corpus = [document(row) for row in (*reads, *candidates)]
        counts = CountVectorizer(stop_words="english", ngram_range=(1, 2)).fit_transform(corpus)
        read_vectors = counts[:len(reads)].toarray()
        candidate_vectors = counts[len(reads):].toarray()
    read_matrix = normalized_vector_matrix(read_vectors)
    dimensions = read_matrix.shape[1]
    candidate_matrix = normalized_vector_matrix(candidate_vectors, dimensions or None)

    def dup_key(read: Mapping[str, Any]) -> tuple[int, int, Any]:
        day = _read_day(read.get("read_at"))
        read_id = read.get("id", 0)
        return (
            0 if day is not None else 1,
            -day.toordinal() if day is not None else 0,
            0 if read_id is None else read_id,
        )

    unique: dict[str, tuple[Mapping[str, Any], np.ndarray]] = {}
    for read, vector in zip(reads, read_matrix):
        raw_rating = read.get("rating")
        if isinstance(raw_rating, (bool, np.bool_)):
            continue
        try:
            rating_val = float(raw_rating or 0)
        except (TypeError, ValueError):
            continue
        if not (math.isfinite(rating_val) and 0 < rating_val <= 5):
            continue
        ident = book_identity(read.get("title", ""), read.get("author", ""))
        prev = unique.get(ident)
        if prev is None or dup_key(read) < dup_key(prev[0]):
            unique[ident] = (read, vector)

    history = sorted(
        unique.values(),
        key=lambda pair: 0 if pair[0].get("id", 0) is None else pair[0].get("id", 0),
    )
    positives = [
        (item, vec) for item, vec in history if float(item.get("rating") or 0) >= 3.5
    ]
    negatives = [
        (item, vec)
        for item, vec in history
        if 0 < float(item.get("rating") or 0) <= 2.5
    ]
    rating_values = np.asarray(
        [float(item.get("rating") or 0) for item, _ in history], dtype=np.float64
    )
    read_ordinals = np.asarray(
        [
            day.toordinal() if (day := _read_day(item.get("read_at"))) else np.nan
            for item, _ in history
        ],
        dtype=np.float64,
    )
    pos_matrix = (
        np.stack([v for _, v in positives])
        if positives
        else np.empty((0, dimensions), dtype=np.float32)
    )
    neg_matrix = (
        np.stack([v for _, v in negatives])
        if negatives
        else np.empty((0, dimensions), dtype=np.float32)
    )
    all_matrix = (
        np.stack([v for _, v in history])
        if history
        else np.empty((0, dimensions), dtype=np.float32)
    )
    history_identities = [
        book_identity(item.get("title", ""), item.get("author", ""))
        for item, _ in history
    ]
    history_index_by_identity = {
        ident: idx for idx, ident in enumerate(history_identities)
    }
    all_history_indices = np.arange(len(history), dtype=np.int64)
    positive_history_indices = np.asarray(
        [
            idx
            for idx, (item, _) in enumerate(history)
            if float(item.get("rating") or 0) >= 3.5
        ],
        dtype=np.int64,
    )
    negative_history_indices = np.asarray(
        [
            idx
            for idx, (item, _) in enumerate(history)
            if 0 < float(item.get("rating") or 0) <= 2.5
        ],
        dtype=np.int64,
    )
    all_positive_columns = np.arange(len(positives), dtype=np.int64)
    all_negative_columns = np.arange(len(negatives), dtype=np.int64)
    positive_column_by_history_index = {
        int(h_idx): col for col, h_idx in enumerate(positive_history_indices)
    }
    negative_column_by_history_index = {
        int(h_idx): col for col, h_idx in enumerate(negative_history_indices)
    }
    author_history_indices: dict[str, list[int]] = {}
    for idx, (item, _) in enumerate(history):
        author_history_indices.setdefault(
            book_identity("", item.get("author", "")), []
        ).append(idx)

    era_fit = None
    if (
        publication_era
        and not exclude_candidate_identity
        and any(item.get("first_publication_year") is not None for item in candidates)
    ):

        def baseline_score(history_rows, history_vectors, query_rows, query_vectors):
            return [
                item["score"]
                for item in _reference_rank_candidates(
                    history_rows,
                    history_vectors,
                    query_rows,
                    query_vectors,
                    exclude_candidate_identity=True,
                    publication_era=False,
                )
            ]

        era_fit = fit_publication_era_signal(
            [item for item, _ in history],
            [vec for _, vec in history],
            baseline_score,
        )

    results: list[dict[str, Any]] = []
    for offset, candidate in enumerate(candidates):
        vec = candidate_matrix[offset : offset + 1]
        positive_sim = (
            vec @ pos_matrix.T
            if len(pos_matrix)
            else np.empty((1, 0), dtype=np.float32)
        )
        negative_sim = (
            vec @ neg_matrix.T
            if len(neg_matrix)
            else np.empty((1, 0), dtype=np.float32)
        )
        all_sim = (
            vec @ all_matrix.T
            if len(all_matrix)
            else np.empty((1, 0), dtype=np.float32)
        )
        author = book_identity("", candidate.get("author", ""))
        excluded_index = (
            history_index_by_identity.get(
                book_identity(candidate.get("title", ""), candidate.get("author", ""))
            )
            if exclude_candidate_identity
            else None
        )
        profile_indices = (
            np.delete(all_history_indices, excluded_index)
            if excluded_index is not None
            else all_history_indices
        )
        excluded_pos_col = positive_column_by_history_index.get(excluded_index)  # type: ignore[arg-type]
        positive_columns = (
            np.delete(all_positive_columns, excluded_pos_col)
            if excluded_pos_col is not None
            else all_positive_columns
        )
        excluded_neg_col = negative_column_by_history_index.get(excluded_index)  # type: ignore[arg-type]
        negative_columns = (
            np.delete(all_negative_columns, excluded_neg_col)
            if excluded_neg_col is not None
            else all_negative_columns
        )
        positive_values = positive_sim[0, positive_columns]
        negative_values = negative_sim[0, negative_columns]
        negative_max = float(negative_values.max()) if len(negative_values) else 0.0
        positive_top = float(
            ranking_mod._top_weighted(positive_values.reshape(1, -1), default=0.25)[0]
        )
        author_ratings = [
            float(history[idx][0].get("rating") or 0)
            for idx in author_history_indices.get(author, [])
            if idx != excluded_index
        ]
        author_mean = (
            sum(author_ratings) / len(author_ratings) if author_ratings else 0.0
        )
        effective_ratings = rating_values[profile_indices]
        global_mean = (
            float(effective_ratings.mean()) if len(effective_ratings) else 3.0
        )
        author_delta = (
            (len(author_ratings) * author_mean + 5 * global_mean)
            / (len(author_ratings) + 5)
            - global_mean
            if author_ratings
            else 0.0
        )
        profile_similarities = all_sim[0, profile_indices]
        kernel_ess = 0.0
        if len(profile_similarities) and np.any(profile_similarities > 0):
            neighbor_positions = np.argsort(-profile_similarities, kind="stable")[
                : min(40, len(profile_indices))
            ]
            neighbors = np.asarray(
                [profile_indices[pos] for pos in neighbor_positions], dtype=np.int64
            )
            similarities = np.maximum(all_sim[0, neighbors].astype(np.float64), 0)
            kernel_weights = (similarities + 1e-8) ** 8
            kernel_rating = float(
                np.dot(kernel_weights, rating_values[neighbors]) / kernel_weights.sum()
            )
            kernel_ess = float(
                kernel_weights.sum() ** 2 / np.dot(kernel_weights, kernel_weights)
            )
            neighbor_days = read_ordinals[neighbors]
            known = np.isfinite(neighbor_days)
            if known.any():
                ages = np.maximum(
                    0, (neighbor_days[known].max() - neighbor_days) / 365.25
                )
                ages[~known] = np.median(ages[known])
                recent_weights = kernel_weights * np.exp(-ages / 8)
                recent_rating = float(
                    np.dot(recent_weights, rating_values[neighbors])
                    / recent_weights.sum()
                )
            else:
                recent_rating = kernel_rating
            local = neighbors[: min(5, len(neighbors))]
            weights = np.maximum(all_sim[0, local], 0) + 1e-4
            local_rating = float(
                np.dot(weights, rating_values[local]) / weights.sum()
            )
        else:
            local_rating = 3.0
            kernel_rating = global_mean
            recent_rating = global_mean

        score = (
            42
            + 48 * positive_top
            - 24 * negative_max
            + 3.5 * (local_rating - 3)
            + 3.5 * author_delta
        )
        kernel_strength = 10 * min(1.0, len(profile_indices) / 100)
        kernel_confidence = kernel_ess / (kernel_ess + 5.0)
        score += kernel_strength * (kernel_rating - global_mean) * kernel_confidence
        recency_strength = 20 * min(1.0, len(profile_indices) / 100)
        score += recency_strength * (recent_rating - kernel_rating)
        if exact_words and len(profile_indices):
            empty_score = 42 + 48 * 0.25
            # Only observed positive matches can add to the empty-history score.
            score = empty_score + 0.4 * (score - (42 if len(positive_values) else empty_score))
        # These scalar-reference cases have no catalog subjects or matching
        # series. Independently compute author and title interest from the
        # remaining rows instead of subtracting from the profile totals.
        if len(profile_indices) >= 2 or (exact_words and len(profile_indices)):
            delta = 18 * sum(r - global_mean for r in author_ratings) / (len(author_ratings) + 2)
            if exact_words and author_ratings:
                if max(author_ratings) >= 3.5 and min(author_ratings) > 2.5:
                    delta += 6
                elif max(author_ratings) <= 2.5:
                    delta -= 4
            if exact_words and (terms := title_terms(candidate.get("title"))):
                overlap = sum(math.asinh(sum(
                    1 if rating_values[i] >= 3.5 else -1 if rating_values[i] <= 2.5 else 0
                    for i in profile_indices if term in title_terms(history[i][0].get("title"))
                )) for term in terms)
                delta += 16 / (16 + len(profile_indices)) * max(-6, min(6, 4 * overlap / len(terms) ** 0.5))
            if abs(delta) >= 0.05:
                score += max(-18, min(18, delta))
        score += (float(candidate.get("source_weight") or 1) - 1) * 5
        metadata_confidence = ranking_mod._metadata_confidence(candidate)
        score = 50 + metadata_confidence * (score - 50)
        era_adjustment = (
            era_fit.adjustment(candidate.get("first_publication_year"))
            if era_fit is not None
            else 0.0
        )
        if era_adjustment:
            score = round(max(0.0, min(100.0, score)), 1) + era_adjustment
        score = max(0.0, min(100.0, score))

        positive_reasons: list[str] = []
        source_reasons: list[str] = []
        caveat_reasons: list[str] = []

        if any(r >= 3.5 for r in author_ratings):
            if any(r <= 2.5 for r in author_ratings):
                caveat_reasons.append(
                    "This author has mixed ratings in your reading history"
                )
            else:
                positive_reasons.append("You rated a book by this author highly")
        elif (
            author_ratings
            and all(r <= 2.5 for r in author_ratings)
            and (author_delta < 0 or exact_words)
        ):
            caveat_reasons.append(
                "Reduced: you rated a book by this author poorly"
                if len(author_ratings) == 1
                else "Reduced: you rated books by this author poorly"
            )

        actual_positive_max = (
            float(positive_values.max()) if len(positive_values) else 0.0
        )
        if len(positive_values) and actual_positive_max > 0.25:
            nearest = positive_columns[int(np.argmax(positive_values))]
            positive_reasons.append(
                f"Closest highly rated title: {positives[nearest][0].get('title', 'a highly rated book')}"
            )

        non_negative_similarities = np.asarray(
            [
                all_sim[0, int(idx)]
                for idx in profile_indices
                if float(history[int(idx)][0].get("rating") or 0) > 2.5
            ],
            dtype=np.float32,
        )
        if len(profile_similarities) > 1 and len(non_negative_similarities):
            baseline_similarity = max(
                0.0,
                min(
                    float(np.median(profile_similarities)),
                    float(np.median(non_negative_similarities)),
                ),
            )
        else:
            baseline_similarity = 0.0

        if (
            len(negative_values)
            and negative_max > 0.25
            and negative_max > baseline_similarity + 0.12
            and (negative_max >= actual_positive_max or score < 50.0)
        ):
            nearest = negative_columns[int(np.argmax(negative_values))]
            nearest_read = negatives[nearest][0]
            nearest_rating = float(nearest_read.get("rating") or 0)
            negative_label = (
                "1–2★"
                if 1.0 <= nearest_rating <= 2.0 and nearest_rating.is_integer()
                else f"{nearest_rating:g}★"
            )
            caveat_reasons.append(
                f"Reduced: similar to a {negative_label} book — {nearest_read.get('title', 'a low-rated book')}"
            )

        if era_adjustment:
            era_reason = format_era_explanation(
                candidate.get("first_publication_year"),
                positive=era_adjustment > 0,
            )
            if era_adjustment > 0:
                positive_reasons.append(era_reason)
            else:
                caveat_reasons.append(era_reason)

        if candidate.get("source_name"):
            source_reasons.append(f"From {candidate['source_name']}")
        if metadata_confidence < 0.65:
            caveat_reasons.append(
                "Ranking confidence reduced because catalog details are sparse"
            )
        results.append(
            {
                **candidate,
                "score": round(score, 1),
                "metadata_confidence": metadata_confidence,
                **(
                    {
                        "publication_era": {
                            **era_fit.diagnostics,
                            "score_adjustment": round(era_adjustment, 4),
                        }
                    }
                    if era_fit is not None
                    else {}
                ),
                "explanation": [*positive_reasons, *source_reasons, *caveat_reasons],
            }
        )
    return results


def _rank_key(rows: Sequence[Mapping[str, Any]]) -> list[tuple[float, int]]:
    return [(-float(item["score"]), int(item["id"])) for item in rows]


def test_read_profile_module_is_separated_from_vectorized_ranker(monkeypatch):
    # read_profile.py must not import ranking.py; ranking.py consumes ReadProfile.
    tree = ast.parse(Path(read_profile_mod.__file__).read_text(encoding="utf-8"))
    imported_modules = {
        node.module or ""
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
    } | {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    }
    assert all("ranking" not in mod for mod in imported_modules)
    ranker_params = inspect.signature(rank_candidates_with_profile).parameters
    assert "reads" not in ranker_params
    assert "read_vectors" not in ranker_params

    reads = [
        {"id": 1, "title": "Dune", "author": "Frank Herbert", "rating": 5, "read_at": "2024-02-01"},
        {"id": 2, "title": "The Left Hand of Darkness", "author": "Ursula K. Le Guin", "rating": 5, "read_at": "2024-03-01"},
        {"id": 3, "title": "Outlier", "author": "Other Writer", "rating": 1, "read_at": "2023-06-15"},
    ]
    read_vecs = [[1.0, 0.0, 0.0], [0.8, 0.6, 0.0], [0.0, 1.0, 0.0]]
    profile = prepare_read_profile(reads, read_vecs, retain_full_rows=False)
    assert isinstance(profile, ReadProfile)

    def fail_if_reprepared(*_args, **_kwargs):
        raise AssertionError("rank_candidates_with_profile should not re-prepare profile")

    monkeypatch.setattr(ranking_mod, "prepare_read_profile", fail_if_reprepared)
    monkeypatch.setattr(ranking_mod, "rehydrate_read_profile_rows", fail_if_reprepared)
    monkeypatch.setattr(read_profile_mod, "prepare_read_profile", fail_if_reprepared)
    monkeypatch.setattr(read_profile_mod, "rehydrate_read_profile_rows", fail_if_reprepared)

    batch_a = [{"id": 10, "title": "Children of Dune", "author": "Frank Herbert"}]
    batch_b = [{"id": 11, "title": "The Dispossessed", "author": "Ursula K. Le Guin"}]
    out_a = rank_candidates_with_profile(
        profile, batch_a, [[0.95, 0.05, 0.0]], publication_era=False
    )
    out_b = rank_candidates_with_profile(
        profile, batch_b, [[0.75, 0.65, 0.0]], publication_era=False
    )
    assert out_a == _reference_rank_candidates(
        reads, read_vecs, batch_a, [[0.95, 0.05, 0.0]], publication_era=False
    )
    assert out_b == _reference_rank_candidates(
        reads, read_vecs, batch_b, [[0.75, 0.65, 0.0]], publication_era=False
    )


def test_read_profile_and_ranker_share_pr459_normalized_identity():
    identity_mod._cached_series_info.cache_clear()
    identity_mod._cached_canonical_part.cache_clear()
    identity_mod._cached_catalog_title_identity_key.cache_clear()
    identity_mod._cached_canonical_author.cache_clear()

    reads = [
        # Duplicate work under format suffix + author initial spacing (#459 canonicalizers)
        {
            "id": 1,
            "title": "The Fifth Season (Unabridged)",
            "author": "N.K. Jemisin",
            "rating": 2,
            "read_at": "2022-01-10",
        },
        {
            "id": 2,
            "title": "The Fifth Season (The Broken Earth, #1)",
            "author": "N. K. Jemisin",
            "rating": 5,
            "read_at": "2025-01-10",
        },
        # Series volume normalization (#459 _cached_series_info)
        {
            "id": 3,
            "title": "Heartstopper (Heartstopper, #2)",
            "author": "Alice Oseman",
            "rating": 5,
            "read_at": "2024-05-01",
        },
        {
            "id": 4,
            "title": "Babel",
            "author": "R.F. Kuang",
            "rating": 5,
            "read_at": "2024-08-01",
        },
    ]
    read_vecs = [
        [1.0, 0.0, 0.0],
        [1.0, 0.0, 0.0],
        [0.0, 1.0, 0.0],
        [0.0, 0.0, 1.0],
    ]
    profile = prepare_read_profile(reads, read_vecs)
    # Duplicate Fifth Season collapses to newer 5-star id=2
    assert profile.size == 3
    assert profile.history_read_ids == (2, 3, 4)

    for idx, ident in enumerate(profile.history_identities):
        title_part, sep, author_part = ident.partition("\x1f")
        assert sep == "\x1f"
        assert author_part == profile.author_keys[idx]

    assert book_identity_and_author_key(
        "Heartstopper (Vol. 2)", "Alice Oseman"
    ) == (
        book_identity("Heartstopper (Heartstopper, #2)", "Alice Oseman"),
        book_canonical_author_key("Alice Oseman"),
    )
    assert book_catalog_title_identity_key(
        "Heartstopper (Vol. 2)"
    ) == book_catalog_title_identity_key("Heartstopper (Heartstopper, #2)")
    assert book_canonical_author_key("R. F. Kuang") == book_canonical_author_key(
        "R.F. Kuang"
    )

    candidates = [
        {"id": 10, "title": "The Obelisk Gate", "author": "N. K. Jemisin"},
        {"id": 11, "title": "Heartstopper (Vol. 2)", "author": "Alice Oseman"},
        {"id": 12, "title": "Yellowface", "author": "R. F. Kuang"},
    ]
    cand_vecs = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
    ranked = rank_candidates_with_profile(
        profile,
        candidates,
        cand_vecs,
        exclude_candidate_identity=True,
        publication_era=False,
    )
    ref = _reference_rank_candidates(
        reads,
        read_vecs,
        candidates,
        cand_vecs,
        exclude_candidate_identity=True,
        publication_era=False,
    )
    assert ranked == ref
    assert "You rated a book by this author highly" in ranked[0]["explanation"]
    # Heartstopper Vol. 2 matches Heartstopper #2 under leave-one-out exclusion
    assert "You rated a book by this author highly" not in ranked[1]["explanation"]
    assert "You rated a book by this author highly" in ranked[2]["explanation"]

    # Verify #459 LRU caches recorded hits across shared normalization calls
    assert identity_mod.derive_series_label("Heartstopper (Vol. 2)") == "Vol. 2"
    assert identity_mod._cached_canonical_part.cache_info().hits > 0
    assert identity_mod._cached_series_info.cache_info().hits > 0
    assert identity_mod._cached_catalog_title_identity_key.cache_info().hits > 0
    assert identity_mod._cached_canonical_author.cache_info().hits > 0

    # Strings longer than 512 characters bypass the bounded LRU caches cleanly
    before_title_size = identity_mod._cached_catalog_title_identity_key.cache_info().currsize
    before_author_size = identity_mod._cached_canonical_author.cache_info().currsize
    long_title = "Long Title " * 60
    long_author = "Long Author " * 60
    assert len(long_title) > 512 and len(long_author) > 512
    assert book_identity_and_author_key(long_title, long_author)[0] == book_identity(
        long_title, long_author
    )
    assert (
        identity_mod._cached_catalog_title_identity_key.cache_info().currsize
        == before_title_size
    )
    assert (
        identity_mod._cached_canonical_author.cache_info().currsize
        == before_author_size
    )


def test_rank_tie_ordering_and_explanation_parity_against_reference_ranker():
    rng = np.random.default_rng(45501)
    years = list(range(1930, 2025, 5))
    reads: list[dict[str, Any]] = []
    read_vecs: list[list[float]] = []

    # 135 history rows (>100 full kernel ramp, >64 batch boundary, duplicate identities,
    # dated & undated reads, mixed/positive/negative authors, and activated era signal).
    for idx in range(135):
        bucket = idx % 9
        year = years[(idx * 7) % len(years)]
        era_shift = 0.85 if year <= 1955 or year >= 1995 else -0.85
        raw_rating = round(min(5.0, max(1.0, 2.3 + 0.25 * bucket + era_shift)))
        reads.append(
            {
                "id": idx + 1,
                "title": f"History Title {idx if idx < 130 else idx - 10}",
                "author": f"Author {(idx if idx < 130 else idx - 10) % 24}",
                "rating": raw_rating,
                "read_at": (
                    None
                    if idx % 19 == 0
                    else (date(2021, 1, 1) + timedelta(days=idx * 2)).isoformat()
                ),
                "first_publication_year": year,
            }
        )
        vec = np.zeros(12, dtype=np.float64)
        vec[bucket] = 1.0
        vec += rng.normal(0.0, 0.08, size=12)
        read_vecs.append(vec.tolist())

    # Multi-batch candidate set (140 > 2 * _BATCH_SIZE) including exact score ties,
    # sparse metadata caveats, source attributions, positive/negative/mixed authors,
    # negative similarity caveats, and leave-one-out overlaps.
    candidates: list[dict[str, Any]] = []
    cand_vecs: list[list[float]] = []
    for c_idx in range(140):
        if c_idx < 25:
            # Overlap with read history to exercise leave-one-out parity
            src_read = reads[c_idx * 3]
            title = src_read["title"]
            author = src_read["author"]
            vec = list(read_vecs[c_idx * 3])
        elif c_idx in (60, 61, 129, 130):
            # Intentional cross-batch candidate ties on identical vectors/metadata
            title = f"Tied Candidate {c_idx}"
            author = "Author 3"
            vec = [1.0] + [0.0] * 11
        else:
            title = f"Candidate {c_idx}"
            author = f"Author {c_idx % 30}"
            vec = rng.normal(size=12).tolist()
        cand: dict[str, Any] = {
            "id": 1000 + c_idx,
            "title": title,
            "author": author,
            "source_weight": 1.0 + (c_idx % 3) * 0.25,
            "first_publication_year": years[c_idx % len(years)] if c_idx % 4 != 0 else None,
        }
        if c_idx % 3 == 0:
            cand["source_name"] = f"Trusted Feed {c_idx % 4}"
        if c_idx % 5 == 0:
            cand["catalog_confidence"] = 0.35 if c_idx % 10 == 0 else 0.92
            cand["description"] = "Short blurb." if c_idx % 10 == 0 else ("Rich description " * 30)
            cand["genres"] = '["Speculative Fiction"]' if c_idx % 10 == 0 else '["Sci-Fi", "History", "Drama", "Classic"]'
        candidates.append(cand)
        cand_vecs.append(vec)

    full_profile = prepare_read_profile(reads, read_vecs, retain_full_rows=True)
    slim_profile = prepare_read_profile(reads, read_vecs, retain_full_rows=False)

    for exclude_identity in (False, True):
        for enable_era in (False, True):
            expected = _reference_rank_candidates(
                reads,
                read_vecs,
                candidates,
                cand_vecs,
                exclude_candidate_identity=exclude_identity,
                publication_era=enable_era,
            )
            via_wrapper = rank_candidates(
                reads,
                read_vecs,
                candidates,
                cand_vecs,
                exclude_candidate_identity=exclude_identity,
                publication_era=enable_era,
            )
            via_full_profile = rank_candidates_with_profile(
                full_profile,
                candidates,
                cand_vecs,
                exclude_candidate_identity=exclude_identity,
                publication_era=enable_era,
            )
            if enable_era and not exclude_identity:
                with pytest.raises(ValueError, match="retain full rows"):
                    rank_candidates_with_profile(
                        slim_profile,
                        candidates,
                        cand_vecs,
                        exclude_candidate_identity=exclude_identity,
                        publication_era=enable_era,
                    )
                via_slim_profile = rank_candidates_with_profile(
                    rehydrate_read_profile_rows(slim_profile, reads),
                    candidates,
                    cand_vecs,
                    exclude_candidate_identity=exclude_identity,
                    publication_era=enable_era,
                )
                assert (
                    rank_candidates(
                        reads,
                        (),
                        candidates,
                        cand_vecs,
                        exclude_candidate_identity=exclude_identity,
                        publication_era=enable_era,
                        read_profile=slim_profile,
                    )
                    == expected
                )
            else:
                via_slim_profile = rank_candidates_with_profile(
                    slim_profile,
                    candidates,
                    cand_vecs,
                    exclude_candidate_identity=exclude_identity,
                    publication_era=enable_era,
                )
            assert via_wrapper == expected
            assert via_full_profile == expected
            assert via_slim_profile == expected
            expected_ranked_order = sorted(
                expected, key=lambda item: (-float(item["score"]), int(item["id"]))
            )
            got_ranked_order = sorted(
                via_full_profile,
                key=lambda item: (-float(item["score"]), int(item["id"])),
            )
            assert [int(item["id"]) for item in got_ranked_order] == [
                int(item["id"]) for item in expected_ranked_order
            ]
            assert [item["explanation"] for item in got_ranked_order] == [
                item["explanation"] for item in expected_ranked_order
            ]
            assert sorted(_rank_key(via_full_profile)) == sorted(_rank_key(expected))

    # Verify tied positive and negative explanation neighbors break ties by earliest read id,
    # and advance cleanly to the next tied read id when the earliest one is excluded.
    tie_reads = [
        {"id": 10, "title": "Loved Tie Early", "author": "Writer A", "rating": 5},
        {"id": 20, "title": "Loved Tie Late", "author": "Writer B", "rating": 5},
        {"id": 15, "title": "Disliked Tie Early", "author": "Writer C", "rating": 1},
        {"id": 25, "title": "Disliked Tie Late", "author": "Writer D", "rating": 1},
        {"id": 30, "title": "Neutral Anchor 1", "author": "Writer E", "rating": 3},
        {"id": 31, "title": "Neutral Anchor 2", "author": "Writer F", "rating": 3},
    ]
    tie_vecs = [
        [1.0, 0.0, 0.0],
        [1.0, 0.0, 0.0],
        [0.0, 1.0, 0.0],
        [0.0, 1.0, 0.0],
        [0.0, 0.0, 1.0],
        [0.0, 0.0, 1.0],
    ]
    tie_cands = [
        {"id": 1, "title": "Loved Tie Early", "author": "Writer A"},
        {"id": 2, "title": "Disliked Tie Early", "author": "Writer C"},
        {"id": 3, "title": "Fresh Candidate", "author": "Writer Z"},
    ]
    tie_cand_vecs = [
        [1.0, 0.0, 0.0],
        [0.0, 1.0, 0.0],
        [0.6, 0.8, 0.0],
    ]
    tie_profile = prepare_read_profile(tie_reads, tie_vecs, retain_full_rows=False)
    for exclude_identity in (False, True):
        got_ties = rank_candidates_with_profile(
            tie_profile,
            tie_cands,
            tie_cand_vecs,
            exclude_candidate_identity=exclude_identity,
            publication_era=False,
        )
        ref_ties = _reference_rank_candidates(
            tie_reads,
            tie_vecs,
            tie_cands,
            tie_cand_vecs,
            exclude_candidate_identity=exclude_identity,
            publication_era=False,
        )
        assert got_ties == ref_ties
        if not exclude_identity:
            assert "Closest highly rated title: Loved Tie Early" in got_ties[0]["explanation"]
            assert "Reduced: similar to a 1–2★ book — Disliked Tie Early" in got_ties[1]["explanation"]
        else:
            assert "Closest highly rated title: Loved Tie Late" in got_ties[0]["explanation"]
            assert "Reduced: similar to a 1–2★ book — Disliked Tie Late" in got_ties[1]["explanation"]


def test_missing_embeddings_and_empty_cohorts_parity():
    # 1. Empty cohorts: empty reads, unrated-only reads, empty candidates, empty positives/negatives
    cand = [
        {"id": 101, "title": "Alpha", "author": "Writer 1", "source_name": "Feed A"},
        {"id": 102, "title": "Beta", "author": "Writer 2", "catalog_confidence": 0.4},
    ]
    cand_vecs = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]]

    expected_empty = _reference_rank_candidates([], [], cand, cand_vecs)
    assert rank_candidates([], [], cand, cand_vecs) == expected_empty
    assert (
        rank_candidates_with_profile(empty_read_profile(), cand, cand_vecs)
        == expected_empty
    )
    assert (
        rank_candidates_with_profile(prepare_read_profile([], []), cand, cand_vecs)
        == expected_empty
    )

    # Unrated / out-of-range reads form an empty rated cohort while preserving vector dimension check
    unrated_reads = [
        {"id": 1, "title": "Unrated", "author": "Writer 1", "rating": 0},
        {"id": 2, "title": "None Rating", "author": "Writer 2", "rating": None},
    ]
    unrated_vecs = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]]
    unrated_profile = prepare_read_profile(unrated_reads, unrated_vecs)
    assert unrated_profile.size == 0
    assert unrated_profile.dimensions == 3
    assert (
        rank_candidates_with_profile(unrated_profile, cand, cand_vecs)
        == _reference_rank_candidates(unrated_reads, unrated_vecs, cand, cand_vecs)
    )
    with pytest.raises(ValueError, match="dimensions"):
        rank_candidates_with_profile(unrated_profile, cand, [[1.0, 0.0], [0.0, 1.0]])

    # Empty candidate cohort returns []
    non_empty_profile = prepare_read_profile(
        [{"id": 1, "title": "Read", "author": "Writer", "rating": 5}],
        [[1.0, 0.0, 0.0]],
    )
    assert rank_candidates_with_profile(non_empty_profile, [], []) == []
    assert rank_candidates([], [], [], []) == []

    # 2. Missing embeddings in sequence and mapping inputs (skip_missing_vectors=True vs False)
    reads_with_missing = [
        {"id": 1, "title": "Duplicate Work", "author": "Author A", "rating": 2, "read_at": "2025-05-01"},
        {"id": 2, "title": "Duplicate Work", "author": "Author A", "rating": 5, "read_at": "2024-01-01"},
        {"id": 3, "title": "Missing Read", "author": "Author B", "rating": 1, "read_at": "2024-06-01"},
        {"id": 4, "title": "Present Disliked", "author": "Author C", "rating": 1, "read_at": "2024-07-01"},
        {"id": 5, "title": "Zero Vector Read", "author": "Author D", "rating": 4, "read_at": "2024-08-01"},
    ]
    # Read id=1 (newer duplicate) and id=3 have missing embeddings; id=2 (older duplicate) has a valid vector.
    seq_read_vecs: list[list[float] | None] = [
        None,
        [1.0, 0.0, 0.0],
        [],
        [0.0, 1.0, 0.0],
        [0.0, 0.0, 0.0],
    ]
    map_read_vecs: dict[int, list[float] | None] = {
        1: None,
        2: [1.0, 0.0, 0.0],
        4: [0.0, 1.0, 0.0],
        5: [0.0, 0.0, 0.0],
    }

    cands_with_missing = [
        {"id": 201, "title": "Kept A", "author": "Author A", "first_publication_year": 1999},
        {"id": 202, "title": "Dropped Missing", "author": "Author B", "first_publication_year": 2005},
        {"id": 203, "title": "Kept C", "author": "Author C", "first_publication_year": 2010},
        {"id": 204, "title": "Zero Candidate", "author": "Author Z"},
    ]
    seq_cand_vecs: list[list[float] | None] = [
        [0.9, 0.1, 0.0],
        None,
        [0.1, 0.9, 0.0],
        [0.0, 0.0, 0.0],
    ]
    map_cand_vecs: dict[int, list[float] | None] = {
        201: [0.9, 0.1, 0.0],
        202: [],
        203: [0.1, 0.9, 0.0],
        204: [0.0, 0.0, 0.0],
    }

    present_reads = [reads_with_missing[1], reads_with_missing[3], reads_with_missing[4]]
    present_read_vecs = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 0.0]]
    present_cands = [cands_with_missing[0], cands_with_missing[2], cands_with_missing[3]]
    present_cand_vecs = [[0.9, 0.1, 0.0], [0.1, 0.9, 0.0], [0.0, 0.0, 0.0]]
    expected_filtered = _reference_rank_candidates(
        present_reads, present_read_vecs, present_cands, present_cand_vecs
    )

    profile_seq = prepare_read_profile(
        reads_with_missing,
        seq_read_vecs,
        retain_full_rows=False,
        skip_missing_vectors=True,
    )
    profile_map = prepare_read_profile(
        reads_with_missing,
        map_read_vecs,
        retain_full_rows=False,
        skip_missing_vectors=True,
    )
    # Rehydration preserves id=2 (the duplicate with an actual vector) rather than id=1
    rehydrated = rehydrate_read_profile_rows(profile_seq, reads_with_missing)
    assert [r["id"] for r in (rehydrated.history_rows or ())] == [2, 4, 5]

    assert (
        rank_candidates_with_profile(
            rehydrated,
            cands_with_missing,
            seq_cand_vecs,
            skip_missing_vectors=True,
        )
        == expected_filtered
    )
    assert (
        rank_candidates_with_profile(
            rehydrate_read_profile_rows(profile_map, reads_with_missing),
            cands_with_missing,
            map_cand_vecs,
            skip_missing_vectors=True,
        )
        == expected_filtered
    )
    assert (
        rank_candidates_with_profile(
            profile_seq,
            cands_with_missing,
            seq_cand_vecs,
            publication_era=False,
            skip_missing_vectors=True,
        )
        == _reference_rank_candidates(
            present_reads,
            present_read_vecs,
            present_cands,
            present_cand_vecs,
            publication_era=False,
        )
    )
    assert (
        rank_candidates(
            reads_with_missing,
            seq_read_vecs,
            cands_with_missing,
            seq_cand_vecs,
            skip_missing_vectors=True,
        )
        == expected_filtered
    )

    # All read embeddings missing -> degrades cleanly to empty cohort when skip_missing_vectors=True
    all_missing_profile = prepare_read_profile(
        reads_with_missing,
        [None] * len(reads_with_missing),
        skip_missing_vectors=True,
    )
    assert all_missing_profile.size == 0
    assert (
        rank_candidates_with_profile(
            all_missing_profile,
            present_cands,
            present_cand_vecs,
            skip_missing_vectors=True,
        )
        == _reference_rank_candidates([], [], present_cands, present_cand_vecs)
    )
    # All candidate embeddings missing -> returns []
    assert (
        rank_candidates_with_profile(
            profile_seq,
            cands_with_missing,
            [None] * len(cands_with_missing),
            skip_missing_vectors=True,
        )
        == []
    )

    # Default skip_missing_vectors=False rejects missing embeddings strictly
    with pytest.raises(ValueError):
        prepare_read_profile(reads_with_missing, seq_read_vecs, skip_missing_vectors=False)
    with pytest.raises(ValueError, match="missing read embedding vector"):
        prepare_read_profile(reads_with_missing, map_read_vecs, skip_missing_vectors=False)
    with pytest.raises(ValueError, match="missing candidate embedding vector"):
        rank_candidates_with_profile(
            profile_seq, cands_with_missing, map_cand_vecs, skip_missing_vectors=False
        )

    # Non-finite (NaN / Inf) and mismatched-dimension vectors are skipped when skip_missing_vectors=True
    corrupt_reads = [
        {"id": 10, "title": "Valid Read A", "author": "Author A", "rating": 5, "read_at": "2024-02-01"},
        {"id": 11, "title": "NaN Read", "author": "Author B", "rating": 1, "read_at": "2024-03-01"},
        {"id": 12, "title": "Inf Read", "author": "Author C", "rating": 2, "read_at": "2024-04-01"},
        {"id": 13, "title": "Wrong Dim Read", "author": "Author D", "rating": 5, "read_at": "2024-05-01"},
        {"id": 14, "title": "Valid Read B", "author": "Author E", "rating": 2, "read_at": "2024-06-01"},
    ]
    corrupt_read_vecs_seq: list[list[float] | None] = [
        [1.0, 0.0, 0.0],
        [float("nan"), 1.0, 0.0],
        [float("inf"), 0.0, 1.0],
        [1.0, 0.0],
        [0.0, 1.0, 0.0],
    ]
    corrupt_read_vecs_map: dict[int, list[float] | None] = {
        10: [1.0, 0.0, 0.0],
        11: [float("nan"), 1.0, 0.0],
        12: [float("-inf"), 0.0, 1.0],
        13: [1.0, 0.0],
        14: [0.0, 1.0, 0.0],
    }
    corrupt_cands = [
        {"id": 301, "title": "Valid Cand 1", "author": "Author A"},
        {"id": 302, "title": "NaN Cand", "author": "Author B"},
        {"id": 303, "title": "Wrong Dim Cand", "author": "Author C"},
        {"id": 304, "title": "Inf Cand", "author": "Author D"},
        {"id": 305, "title": "Valid Cand 2", "author": "Author E"},
    ]
    corrupt_cand_vecs_seq: list[list[float] | None] = [
        [0.8, 0.2, 0.0],
        [0.0, float("nan"), 1.0],
        [0.5, 0.5],
        [0.0, 0.0, float("inf")],
        [0.2, 0.8, 0.0],
    ]
    corrupt_cand_vecs_map: dict[int, list[float] | None] = {
        301: [0.8, 0.2, 0.0],
        302: [0.0, float("nan"), 1.0],
        303: [0.5, 0.5],
        304: [0.0, 0.0, float("inf")],
        305: [0.2, 0.8, 0.0],
    }
    expected_corrupt_filtered = _reference_rank_candidates(
        [corrupt_reads[0], corrupt_reads[4]],
        [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]],
        [corrupt_cands[0], corrupt_cands[4]],
        [[0.8, 0.2, 0.0], [0.2, 0.8, 0.0]],
    )
    corrupt_prof_seq = prepare_read_profile(
        corrupt_reads, corrupt_read_vecs_seq, skip_missing_vectors=True
    )
    corrupt_prof_map = prepare_read_profile(
        corrupt_reads, corrupt_read_vecs_map, skip_missing_vectors=True
    )
    assert corrupt_prof_seq.history_read_ids == (10, 14)
    assert corrupt_prof_map.history_read_ids == (10, 14)
    assert (
        rank_candidates_with_profile(
            corrupt_prof_seq,
            corrupt_cands,
            corrupt_cand_vecs_seq,
            skip_missing_vectors=True,
        )
        == expected_corrupt_filtered
    )
    assert (
        rank_candidates_with_profile(
            corrupt_prof_map,
            corrupt_cands,
            corrupt_cand_vecs_map,
            skip_missing_vectors=True,
        )
        == expected_corrupt_filtered
    )
    with pytest.raises(ValueError):
        prepare_read_profile(
            corrupt_reads[:2], corrupt_read_vecs_seq[:2], skip_missing_vectors=False
        )
    with pytest.raises(ValueError):
        rank_candidates_with_profile(
            corrupt_prof_seq,
            corrupt_cands[:2],
            corrupt_cand_vecs_seq[:2],
            skip_missing_vectors=False,
        )


def test_scoring_batch_and_historical_replay_parity_including_empty_cohorts_and_missing_embeddings(
    tmp_path,
    monkeypatch,
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "replay_parity.db"))
    monkeypatch.setattr(settings, "embedding_backend", "local")
    monkeypatch.setattr(settings, "embedding_model", "hashing-768")
    initialize()
    embedder = LocalHashingEmbedder()

    # Phase 1: Empty rated-read cohort (only an unrated read + accepted candidates + to-read boost)
    with connect() as con:
        con.execute("DELETE FROM recommendation_runs")
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM reads")
        source_id = con.execute(
            "SELECT id FROM sources WHERE url='builtin://upcoming'"
        ).fetchone()[0]
        con.execute(
            "INSERT INTO reads(id, title, author, rating, read_at, source) "
            "VALUES (1, 'Unrated Prior Read', 'Some Author', NULL, '2024-01-01', 'fixture')"
        )
        con.execute(
            "INSERT INTO candidates(id, title, author, description, genres, source_id, status, normalized_key) "
            "VALUES "
            "(10, 'Empty Cohort Candidate A', 'Writer One', 'Detailed literary fiction synopsis ' || ?, '[\"Literary Fiction\", \"History\"]', ?, 'new', 'empty cohort candidate a::writer one'),"
            "(11, 'Empty Cohort Candidate B', 'Writer Two', 'Short note', '[]', ?, 'new', 'empty cohort candidate b::writer two')",
            ("word " * 80, source_id, source_id),
        )
        con.execute(
            "INSERT INTO candidate_quality(candidate_id, quality_status, quality_score, metadata_confidence) "
            "VALUES (10, 'accepted', 0.95, 1.0), (11, 'accepted', 0.40, 0.4) "
            "ON CONFLICT(candidate_id) DO UPDATE SET quality_status=excluded.quality_status, "
            "quality_score=excluded.quality_score, metadata_confidence=excluded.metadata_confidence"
        )
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf, title, author, added_at) "
            "VALUES ('to-read', 'Empty Cohort Candidate A', 'Writer One', '2025-01-01')"
        )
        con.commit()

    written_empty = asyncio.run(score_all(embedder=embedder))
    assert written_empty == 2

    with connect() as con:
        batch_row = con.execute(
            "SELECT id FROM scoring_batches ORDER BY captured_at DESC LIMIT 1"
        ).fetchone()
        assert batch_row is not None
        empty_batch = load_scoring_batch(con, str(batch_row["id"]))
        assert empty_batch is not None
        assert empty_batch["decision"]["rated_read_inputs"] == []

        replayed_empty = replay_scoring_batch(empty_batch)
        assert replayed_empty["verification"]["matches_archived"] is True
        assert replayed_empty["verification"]["candidate_ids_match"] is True
        assert replayed_empty["verification"]["explanations_match"] is True
        assert replayed_empty["verification"]["max_score_drift"] == 0.0
        assert replayed_empty["verification"]["max_base_score_drift"] == 0.0
        assert verify_scoring_batch_replay(empty_batch)["matches_archived"] is True

        cand_inputs = empty_batch["decision"]["candidate_inputs"]
        vec_map = {
            (v["entity_type"], int(v["entity_id"])): np.frombuffer(
                bytes(v["vector_bytes"]), dtype="<f4"
            )
            for v in empty_batch["decision"]["vectors"]
        }
        ref_empty = _reference_rank_candidates(
            [],
            [],
            cand_inputs,
            [vec_map[("candidate", int(c["id"]))] for c in cand_inputs],
        )
        for rep_item, ref_item in zip(replayed_empty["candidate_outputs"], ref_empty):
            assert rep_item["base_score"] == ref_item["score"]
            assert rep_item["metadata_confidence"] == ref_item["metadata_confidence"]

    # Missing archived vector in replay_scoring_batch raises a clear ValueError
    broken_batch = json.loads(json.dumps(empty_batch["decision"], default=str))
    broken_batch["vectors"] = []
    with pytest.raises(ValueError, match="Missing archived candidate vector"):
        replay_scoring_batch(broken_batch)

    # Phase 2: Populated cohort with corrupted/missing cached SQLite embeddings regenerated cleanly
    with connect() as con:
        con.execute(
            "INSERT INTO reads(id, title, author, rating, read_at, source) "
            "VALUES "
            "(2, 'Loved Space Opera', 'Writer One', 5, '2024-06-01', 'fixture'),"
            "(3, 'Disliked Thriller', 'Writer Three', 1, '2024-07-01', 'fixture')"
        )
        # Seed a corrupt zero-byte cached embedding row for read id=2 and delete candidate 11's cache row
        con.execute(
            "INSERT OR REPLACE INTO embeddings(entity_type, entity_id, backend, model, vector, dimensions, content_hash) "
            "VALUES ('read', 2, ?, ?, X'', 0, 'corrupt')",
            (embedder.name, embedder.model),
        )
        con.execute("DELETE FROM embeddings WHERE entity_type='candidate' AND entity_id=11")
        con.commit()

    regenerated = asyncio.run(
        cached_vectors(
            embedder,
            "read",
            [
                {
                    "id": 2,
                    "title": "Loved Space Opera",
                    "author": "Writer One",
                    "rating": 5,
                }
            ],
        )
    )
    assert len(regenerated) == 1 and len(regenerated[0]) == 768

    written_populated = asyncio.run(score_all(embedder=embedder))
    assert written_populated == 2

    with connect() as con:
        latest_row = con.execute(
            "SELECT id FROM scoring_batches ORDER BY rowid DESC LIMIT 1"
        ).fetchone()
        populated_batch = load_scoring_batch(con, str(latest_row["id"]))
        assert populated_batch is not None
        replayed_pop = replay_scoring_batch(populated_batch)
        assert replayed_pop["verification"]["matches_archived"] is True
        assert replayed_pop["verification"]["candidate_ids_match"] is True
        assert replayed_pop["verification"]["explanations_match"] is True
        assert replayed_pop["verification"]["max_score_drift"] == 0.0
        assert replayed_pop["verification"]["max_base_score_drift"] == 0.0

        decision = populated_batch["decision"]
        pop_vec_map = {
            (v["entity_type"], int(v["entity_id"])): np.frombuffer(
                bytes(v["vector_bytes"]), dtype="<f4"
            )
            for v in decision["vectors"]
        }
        ref_pop = _reference_rank_candidates(
            decision["rated_read_inputs"],
            [pop_vec_map[("read", int(r["id"]))] for r in decision["rated_read_inputs"]],
            decision["candidate_inputs"],
            [
                pop_vec_map[("candidate", int(c["id"]))]
                for c in decision["candidate_inputs"]
            ],
            exact_words=True,
        )
        for rep_item, ref_item in zip(replayed_pop["candidate_outputs"], ref_pop):
            assert rep_item["base_score"] == ref_item["score"]
            expected_expl = (
                ["On your Goodreads to-read shelf", *ref_item["explanation"]]
                if rep_item["on_goodreads_to_read"]
                else ref_item["explanation"]
            )
            assert rep_item["explanation"] == expected_expl

        broken_read_batch = {
            **decision,
            "vectors": [
                v for v in decision["vectors"] if v["entity_type"] != "read"
            ],
            "_vector_artifacts": [
                v
                for v in decision.get("_vector_artifacts", [])
                if v["entity_type"] != "read"
            ],
        }
        with pytest.raises(ValueError, match="Missing archived read vector"):
            replay_scoring_batch(broken_read_batch)

    # Phase 3: Offline expanding replay harness parity check
    scripts_dir = str(Path(__file__).parents[1] / "scripts")
    monkeypatch.syspath_prepend(scripts_dir)
    import evaluate_ranking_experiments as experiments

    records = []
    start_day = datetime(2022, 1, 1)
    for index in range(104):
        day_val = start_day if index < 100 else start_day + timedelta(days=1)
        records.append(
            (
                day_val,
                {
                    "id": index + 1,
                    "title": f"Replay Book {index + 1}",
                    "author": f"Replay Author {index % 9}",
                    "rating": (index % 5) + 1,
                    "read_at": day_val.date().isoformat(),
                },
                np.asarray(
                    [1.0, (index % 7) / 7.0, (index % 5) / 5.0, 0.25],
                    dtype=np.float32,
                ),
            )
        )
    replay_result = experiments.replay(records)
    assert replay_result[-1]["compared_predictions"] == 4
    assert replay_result[-1]["mismatches_at_served_precision"] == 0
    assert replay_result[-1]["max_score_error_points"] == 0.0

    import evaluate_historical_ratings as historical

    # min_history=1 exercises 1-day prior cohort and experiments.replay(min_history=0) exercises empty day-0 cohort
    day0_replay = experiments.replay(records[:6], min_history=0)
    assert day0_replay[-1]["compared_predictions"] == 6
    assert day0_replay[-1]["mismatches_at_served_precision"] == 0
    assert day0_replay[-1]["max_score_error_points"] == 0.0
    first_day_items = [r[1] for r in records[:6]]
    first_day_vecs = [r[2] for r in records[:6]]
    expected_day0 = _reference_rank_candidates([], [], first_day_items, first_day_vecs)
    np.testing.assert_array_equal(
        day0_replay[4]["current"],
        np.asarray([row["score"] for row in expected_day0], dtype=np.float64),
    )

    hist_ratings, hist_scores, *_ = historical.replay(records[98:104], min_history=1)
    assert len(hist_ratings) == 6
    expected_day1 = _reference_rank_candidates(
        [r[1] for r in records[98:100]],
        [r[2] for r in records[98:100]],
        [r[1] for r in records[100:104]],
        [r[2] for r in records[100:104]],
    )
    np.testing.assert_array_equal(
        hist_scores[2:],
        np.asarray([row["score"] for row in expected_day1], dtype=np.float64),
    )


def test_quarter_star_fractional_ratings_parity_and_explanations():
    reads = [
        {"id": 1, "title": "Quarter Star Dislike", "author": "Author Q1", "rating": 0.25, "read_at": "2024-01-10"},
        {"id": 2, "title": "Two Half Dislike", "author": "Author Mixed", "rating": 2.5, "read_at": "2024-02-10"},
        {"id": 3, "title": "Three Quarter Neutral", "author": "Author N", "rating": 3.25, "read_at": "2024-03-10"},
        {"id": 4, "title": "Three Half Positive", "author": "Author Mixed", "rating": 3.5, "read_at": "2024-04-10"},
        {"id": 5, "title": "Four Three Quarter Favorite", "author": "Author P", "rating": 4.75, "read_at": "2024-05-10"},
        {"id": 6, "title": "Integer Dislike", "author": "Author Int", "rating": 2, "read_at": "2024-06-10"},
    ]
    read_vecs = [
        [1.0, 0.0, 0.0, 0.0],
        [0.0, 1.0, 0.0, 0.0],
        [0.0, 0.0, 1.0, 0.0],
        [0.0, 0.0, 0.0, 1.0],
        [0.6, 0.0, 0.0, 0.8],
        [-1.0, 0.0, 0.0, 0.0],
    ]
    candidates = [
        {"id": 101, "title": "Near Quarter Dislike", "author": "New A", "source_name": "Feed"},
        {"id": 102, "title": "Near Two Half Dislike", "author": "Author Mixed", "source_name": "Feed"},
        {"id": 103, "title": "Near Three Half Positive", "author": "Author P", "source_name": "Feed"},
        {"id": 104, "title": "Near Integer Dislike", "author": "New B", "source_name": "Feed"},
        {"id": 105, "title": "Two Half Dislike", "author": "Author Mixed", "source_name": "Feed"},
    ]
    cand_vecs = [
        [1.0, 0.0, 0.0, 0.0],
        [0.0, 1.0, 0.0, 0.0],
        [0.0, 0.0, 0.0, 1.0],
        [-1.0, 0.0, 0.0, 0.0],
        [0.0, 1.0, 0.0, 0.0],
    ]

    full_profile = prepare_read_profile(reads, read_vecs, retain_full_rows=True)
    slim_profile = prepare_read_profile(reads, read_vecs, retain_full_rows=False)
    rehydrated = rehydrate_read_profile_rows(slim_profile, reads)
    assert rehydrated.history_rows == full_profile.history_rows
    assert list(full_profile.positive_history_indices) == [3, 4]  # 3.5 and 4.75
    assert list(full_profile.negative_history_indices) == [0, 1, 5]  # 0.25, 2.5, 2
    assert list(full_profile.non_negative_history_indices) == [2, 3, 4]  # > 2.5

    for exclude in (False, True):
        expected = _reference_rank_candidates(
            reads,
            read_vecs,
            candidates,
            cand_vecs,
            exclude_candidate_identity=exclude,
            publication_era=False,
        )
        got_full = rank_candidates_with_profile(
            full_profile,
            candidates,
            cand_vecs,
            exclude_candidate_identity=exclude,
            publication_era=False,
        )
        got_slim = rank_candidates_with_profile(
            slim_profile,
            candidates,
            cand_vecs,
            exclude_candidate_identity=exclude,
            publication_era=False,
        )
        assert got_full == expected
        assert got_slim == expected

    by_id = {item["id"]: item for item in rank_candidates_with_profile(slim_profile, candidates, cand_vecs, publication_era=False)}
    assert "Reduced: similar to a 0.25★ book — Quarter Star Dislike" in by_id[101]["explanation"]
    assert "Reduced: similar to a 2.5★ book — Two Half Dislike" in by_id[102]["explanation"]
    assert "This author has mixed ratings in your reading history" in by_id[102]["explanation"]
    assert "Closest highly rated title: Three Half Positive" in by_id[103]["explanation"]
    assert "Reduced: similar to a 1–2★ book — Integer Dislike" in by_id[104]["explanation"]

    sub = full_profile.subset([0, 1, 2, 3, 4])
    expected_sub = _reference_rank_candidates(
        reads[:5], read_vecs[:5], candidates, cand_vecs, publication_era=False
    )
    assert rank_candidates_with_profile(sub, candidates, cand_vecs, publication_era=False) == expected_sub


def test_read_profile_contributor_identity_keys_and_merged_archive_replay_parity(
    tmp_path: Path, monkeypatch
):
    from afterword_engine.decision_evidence import (
        load_decision_evidence,
        verify_decision_evidence_replay,
    )
    from afterword_engine.main import tracked_recommendations
    from afterword_engine.scoring_evidence import SCORING_POLICY_VERSION

    reads = [
        {
            "id": 1,
            "title": "The Talisman",
            "author": "Stephen King",
            "additional_authors": "Peter Straub",
            "rating": 5,
            "read_at": "2024-02-10",
            "first_publication_year": 1984,
        },
        {
            "id": 2,
            "title": "Good Omens",
            "author": "Terry Pratchett & Neil Gaiman (Goodreads Author)",
            "additional_authors": "",
            "rating": 5,
            "read_at": "2024-04-15",
            "first_publication_year": 1990,
        },
        {
            "id": 3,
            "title": "Anonymous Anthology",
            "author": "Unknown author",
            "additional_authors": "Various",
            "rating": 5,
            "read_at": "2024-05-01",
            "first_publication_year": 2005,
        },
        {
            "id": 4,
            "title": "Slump Thriller",
            "author": "James Tiptree Jr.",
            "additional_authors": "Coauthor Low (Author)",
            "rating": 1,
            "read_at": "2024-06-12",
            "first_publication_year": 1978,
        },
        {
            "id": 5,
            "title": "Baseline Contemporary",
            "author": "N. K. Jemisin",
            "additional_authors": "",
            "rating": 4,
            "read_at": "2024-08-20",
            "first_publication_year": 2020,
        },
    ]
    read_vecs = [
        [1.0, 0.1, 0.0, 0.0],
        [0.1, 1.0, 0.0, 0.0],
        [0.0, 0.0, 1.0, 0.0],
        [0.0, 0.0, 0.0, 1.0],
        [0.6, 0.6, 0.2, 0.0],
    ]
    candidates = [
        {
            "id": 101,
            "title": "Ghost Story",
            "author": "Peter Straub (Goodreads Author)",
            "source_name": "Feed",
            "first_publication_year": 1979,
        },
        {
            "id": 102,
            "title": "Black House",
            "author": "Stephen King and Peter Straub",
            "source_name": "Feed",
            "first_publication_year": 2001,
        },
        {
            "id": 103,
            "title": "Neverwhere",
            "author": "Neil Gaiman",
            "source_name": "Feed",
            "first_publication_year": 1996,
        },
        {
            "id": 104,
            "title": "Mystery Collection",
            "author": "Unknown author",
            "source_name": "Feed",
            "first_publication_year": 2010,
        },
        {
            "id": 105,
            "title": "Edited Volume",
            "author": "Coauthor Low",
            "source_name": "Feed",
            "first_publication_year": 1982,
        },
        {
            "id": 106,
            "title": "TheTalisman",
            "author": "Stephen King",
            "additional_authors": "Peter Straub",
            "source_name": "Feed",
            "first_publication_year": 1984,
        },
    ]
    # Fix typo in candidate 106 title so leave-one-out matches read id=1 ("The Talisman")
    candidates[-1]["title"] = "The Talisman"
    cand_vecs = [
        [0.95, 0.15, 0.0, 0.0],
        [0.95, 0.15, 0.0, 0.0],
        [0.15, 0.95, 0.0, 0.0],
        [0.0, 0.0, 0.95, 0.05],
        [0.0, 0.0, 0.05, 0.95],
        [1.0, 0.1, 0.0, 0.0],
    ]

    full_profile = prepare_read_profile(reads, read_vecs, retain_full_rows=True)
    slim_profile = prepare_read_profile(reads, read_vecs, retain_full_rows=False)
    rehydrated = rehydrate_read_profile_rows(slim_profile, reads)
    legacy_profile = prepare_read_profile(
        reads, read_vecs, retain_full_rows=False, legacy_author_keys=True
    )

    for idx, ident in enumerate(full_profile.history_identities):
        assert ident.partition("\x1f")[2] == full_profile.author_keys[idx]
    assert full_profile.contributor_keys == slim_profile.contributor_keys
    assert full_profile.author_history_indices == slim_profile.author_history_indices
    assert rehydrated.contributor_keys == full_profile.contributor_keys
    assert "peter straub" in full_profile.author_history_indices
    assert "neil gaiman" in full_profile.author_history_indices
    assert "coauthor low" in full_profile.author_history_indices
    assert "" not in full_profile.author_history_indices
    assert "unknown author" not in full_profile.author_history_indices
    assert "various" not in full_profile.author_history_indices
    assert full_profile.contributor_keys[2] == frozenset()

    for exclude in (False, True):
        for pub_era in (False, True):
            expected = rank_candidates(
                reads,
                read_vecs,
                candidates,
                cand_vecs,
                exclude_candidate_identity=exclude,
                publication_era=pub_era,
            )
            assert (
                rank_candidates_with_profile(
                    full_profile,
                    candidates,
                    cand_vecs,
                    exclude_candidate_identity=exclude,
                    publication_era=pub_era,
                )
                == expected
            )
            if not pub_era or exclude:
                assert (
                    rank_candidates_with_profile(
                        slim_profile,
                        candidates,
                        cand_vecs,
                        exclude_candidate_identity=exclude,
                        publication_era=pub_era,
                    )
                    == expected
                )
            assert (
                rank_candidates_with_profile(
                    rehydrated,
                    candidates,
                    cand_vecs,
                    exclude_candidate_identity=exclude,
                    publication_era=pub_era,
                )
                == expected
            )

    ranked_by_id = {
        item["id"]: item
        for item in rank_candidates_with_profile(
            slim_profile, candidates, cand_vecs, publication_era=False
        )
    }
    legacy_by_id = {
        item["id"]: item
        for item in rank_candidates_with_profile(
            legacy_profile, candidates, cand_vecs, publication_era=False
        )
    }
    # Solo Peter Straub (101) and King & Straub collaboration (102) both match The Talisman once (no double-count).
    assert ranked_by_id[101]["score"] == ranked_by_id[102]["score"]
    assert "You rated a book by this author highly" in ranked_by_id[101]["explanation"]
    assert ranked_by_id[101]["score"] > legacy_by_id[101]["score"]
    assert "You rated a book by this author highly" in ranked_by_id[103]["explanation"]
    assert "You rated a book by this author highly" not in ranked_by_id[104]["explanation"]
    assert "Reduced: you rated a book by this author poorly" in ranked_by_id[105]["explanation"]

    # Subset preserves contributor_keys and matches fresh prepare_read_profile on the subset.
    sub_profile = full_profile.subset([0, 1, 3])
    expected_sub = rank_candidates(
        [reads[0], reads[1], reads[3]],
        [read_vecs[0], read_vecs[1], read_vecs[3]],
        candidates,
        cand_vecs,
        publication_era=False,
    )
    assert (
        rank_candidates_with_profile(
            sub_profile, candidates, cand_vecs, publication_era=False
        )
        == expected_sub
    )

    # Merged-archive replay parity across scoring_evidence (v3 + legacy v2) and decision_evidence.
    db_path = tmp_path / "contributor-read-profile-archive.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize()
    embedder = LocalHashingEmbedder()

    with connect() as con:
        con.execute("DELETE FROM recommendation_runs")
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM reads")
        source_id = con.execute(
            "SELECT id FROM sources WHERE url='builtin://upcoming'"
        ).fetchone()[0]
        con.execute(
            "INSERT INTO reads(id, title, author, additional_authors, rating, read_at, source) VALUES "
            "(1, 'The Talisman', 'Stephen King', 'Peter Straub', 5, '2024-02-10', 'goodreads_csv'),"
            "(2, 'Good Omens', 'Terry Pratchett', 'Neil Gaiman (Goodreads Author)', 5, '2024-04-15', 'goodreads_csv'),"
            "(3, 'Slump Thriller', 'Other Author', 'Coauthor Low', 1, '2024-06-12', 'goodreads_csv')"
        )
        con.execute(
            "INSERT INTO candidates(id, title, author, description, genres, source_id, status, normalized_key) VALUES "
            "(10, 'Ghost Story', 'Peter Straub (Goodreads Author)', 'A literary horror novel ' || ?, '[\"Horror\", \"Fiction\"]', ?, 'new', 'ghost story::peter straub'),"
            "(11, 'Neverwhere', 'Neil Gaiman', 'Urban fantasy beneath London ' || ?, '[\"Fantasy\", \"Fiction\"]', ?, 'new', 'neverwhere::neil gaiman'),"
            "(12, 'Low Followup', 'Coauthor Low (Author)', 'Sparse thriller synopsis ' || ?, '[\"Thriller\"]', ?, 'new', 'low followup::coauthor low')",
            ("word " * 40, source_id, "word " * 40, source_id, "word " * 40, source_id),
        )
        con.execute(
            "INSERT INTO candidate_quality(candidate_id, quality_status, quality_score, metadata_confidence) VALUES "
            "(10, 'accepted', 0.92, 0.95), (11, 'accepted', 0.91, 0.95), (12, 'accepted', 0.85, 0.90) "
            "ON CONFLICT(candidate_id) DO UPDATE SET quality_status=excluded.quality_status, "
            "quality_score=excluded.quality_score, metadata_confidence=excluded.metadata_confidence"
        )
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf, source, title, author, added_at) VALUES "
            "('to-read', 'storygraph_csv', 'Ghost Story', 'Peter Straub', '2025-01-10')"
        )
        con.commit()

    assert asyncio.run(score_all(embedder=embedder)) == 3

    with connect() as con:
        batch_id = str(
            con.execute(
                "SELECT score_batch_id FROM candidates WHERE id=10"
            ).fetchone()[0]
        )
        archived_batch = load_scoring_batch(con, batch_id)
        assert archived_batch is not None
        assert archived_batch["decision"]["policy"]["version"] == SCORING_POLICY_VERSION

        replayed_v3 = replay_scoring_batch(archived_batch)
        assert replayed_v3["verification"]["matches_archived"] is True
        assert replayed_v3["verification"]["candidate_ids_match"] is True
        assert replayed_v3["verification"]["explanations_match"] is True
        assert replayed_v3["verification"]["max_score_drift"] == 0.0
        assert replayed_v3["verification"]["max_base_score_drift"] == 0.0
        assert verify_scoring_batch_replay(archived_batch)["matches_archived"] is True

        out_by_id = {
            int(item["candidate_id"]): item
            for item in replayed_v3["candidate_outputs"]
        }
        assert out_by_id[10]["explanation"][0] == "On your StoryGraph to-read shelf"
        assert "You rated a book by this author highly" in out_by_id[10]["explanation"]
        assert "You rated a book by this author highly" in out_by_id[11]["explanation"]

        served_rows, served_run_id = tracked_recommendations(
            status="recommended", limit=10, offset=0, connection=con
        )
        assert len(served_rows) == 3
        assert served_run_id is not None
        served_evidence = load_decision_evidence(con, served_run_id)
        assert served_evidence is not None
        decision_verify = verify_decision_evidence_replay(served_evidence)
        assert decision_verify["matches_archived"] is True
        assert decision_verify["max_score_drift"] == 0.0
