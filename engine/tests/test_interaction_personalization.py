import cProfile
import json
import pstats
import sqlite3
from datetime import UTC, datetime, timedelta

import numpy as np
import afterword_engine.event_reversals as event_reversals
import afterword_engine.interaction_personalization as ip
from afterword_engine.interaction_personalization import (
    MAX_INTERACTION_EVENTS,
    _latest_observations,
    personalize_recommendations,
)


NOW = datetime(2026, 9, 24, 12, tzinfo=UTC)


def interaction(number, event_type, subject, *, value=None, days_ago=0):
    occurred = (NOW - timedelta(days=days_ago)).isoformat()
    return {
        "id": number,
        "candidate_id": number,
        "event_type": event_type,
        "value": value,
        "occurred_at": occurred,
        "title": f"Interaction book {number}",
        "author": f"Writer {number}",
        "genres": [subject],
    }


def candidate(number, subject, score, *, status="recommended", confidence=1.0):
    return {
        "id": number,
        "title": f"Candidate {number}",
        "author": f"Candidate writer {number}",
        "genres": [subject],
        "score": score,
        "status": status,
        "metadata_confidence": confidence,
        "explanation": [],
    }


def split_preference_events(count=6):
    events = [
        interaction(i, "save", "Solar myth")
        for i in range(1, count + 1)
    ]
    events.extend(
        interaction(count + i, "reject", "Dark thriller")
        for i in range(1, count + 1)
    )
    return events


def test_confident_interactions_adjust_and_reorder_live_recommendations():
    recommendations = [
        candidate(101, "Dark thriller", 50),
        candidate(102, "Solar myth", 49),
        candidate(103, "Solar myth", 49, status="saved"),
    ]

    ranked, diagnostics = personalize_recommendations(
        recommendations, split_preference_events(), now=NOW
    )

    assert [item["id"] for item in ranked] == [102, 101, 103]
    assert ranked[0]["score"] > 49
    assert ranked[1]["score"] < 50
    assert ranked[2]["score"] == 49
    assert diagnostics == {
        "applied": True,
        "observed_books": 12,
        "qualified_features": 2,
        "semantic_evidence_books": 0,
        "semantic_adjusted_candidates": 0,
        "adjusted_candidates": 2,
        "max_score_adjustment": 2.0,
    }
    assert "Raised using books you shortlisted, added to Librarr, or rated highly" in ranked[0]["explanation"][-1]
    assert "imported" not in ranked[0]["explanation"][-1]
    assert "subject Solar myth" in ranked[0]["explanation"][-1]
    assert "subject Dark thriller" in ranked[1]["explanation"][-1]


def test_weak_or_unobserved_signals_leave_champion_order_unchanged():
    events = split_preference_events(count=5)
    events.extend(
        {
            **interaction(100 + i, "visible", "Solar myth"),
            "title": f"Unclicked book {i}",
        }
        for i in range(20)
    )
    recommendations = [
        candidate(101, "Dark thriller", 50),
        candidate(102, "Solar myth", 49),
    ]

    ranked, diagnostics = personalize_recommendations(
        recommendations, events, now=NOW
    )

    assert [item["id"] for item in ranked] == [101, 102]
    assert [item["score"] for item in ranked] == [50, 49]
    assert diagnostics["applied"] is False
    assert diagnostics["observed_books"] == 10
    assert diagnostics["adjusted_candidates"] == 0


def test_latest_restore_and_neutral_rating_clear_older_actions():
    events = split_preference_events()
    # The first rejection is later restored, and the first save is later
    # replaced by a neutral three-star read. Neither old label remains active.
    events.extend(
        [
            {
                **interaction(13, "restore", "Dark thriller"),
                "title": "Interaction book 7",
                "author": "Writer 7",
            },
            {
                **interaction(14, "read", "Solar myth", value=3),
                "title": "Interaction book 1",
                "author": "Writer 1",
            },
        ]
    )

    ranked, diagnostics = personalize_recommendations(
        [candidate(101, "Solar myth", 50), candidate(102, "Dark thriller", 50)],
        events,
        now=NOW,
    )

    assert diagnostics["observed_books"] == 10
    assert diagnostics["applied"] is False
    assert [item["score"] for item in ranked] == [50, 50]


def test_older_interactions_decay_out():
    events = [
        interaction(i, "save", "Solar myth", days_ago=2_900)
        for i in range(1, 7)
    ]
    events.extend(
        interaction(6 + i, "reject", "Dark thriller", days_ago=2_900)
        for i in range(1, 7)
    )

    ranked, diagnostics = personalize_recommendations(
        [
            candidate(101, "Solar myth", 50, confidence=0.4),
            candidate(102, "Dark thriller", 50, confidence=0.4),
        ],
        events,
        now=NOW,
    )

    assert diagnostics["applied"] is False
    assert [item["score"] for item in ranked] == [50, 50]


def test_sparse_candidate_metadata_scales_down_adjustment():
    ranked, diagnostics = personalize_recommendations(
        [candidate(101, "Solar myth", 50, confidence=0.25)],
        split_preference_events(),
        now=NOW,
    )

    assert diagnostics["applied"] is True
    assert ranked[0]["score"] == 50.5
    assert diagnostics["max_score_adjustment"] == 0.5


def test_five_star_and_one_star_attributed_reads_are_preference_signals():
    events = [
        interaction(i, "read", "Solar myth", value=5)
        for i in range(1, 7)
    ]
    events.extend(
        interaction(6 + i, "read", "Dark thriller", value=1)
        for i in range(1, 7)
    )

    ranked, diagnostics = personalize_recommendations(
        [candidate(101, "Dark thriller", 50), candidate(102, "Solar myth", 50)],
        events,
        now=NOW,
    )

    assert diagnostics["applied"] is True
    assert ranked[0]["id"] == 102
    assert ranked[0]["score"] > ranked[1]["score"]


def test_semantic_neighbor_learning_generalizes_beyond_repeated_subjects():
    events = []
    vectors = {}
    for index in range(6):
        saved = interaction(index + 1, "save", f"Unique saved topic {index}")
        rejected = interaction(index + 7, "reject", f"Unique rejected topic {index}")
        events.extend((saved, rejected))
        vectors[index + 1] = [1.0, index * 0.01]
        vectors[index + 7] = [-1.0, index * 0.01]
    candidates = [
        candidate(101, "Never seen label", 50),
        candidate(102, "Another unseen label", 50),
    ]

    ranked, diagnostics = personalize_recommendations(
        candidates,
        events,
        now=NOW,
        interaction_vectors=vectors,
        candidate_vectors={101: [1.0, 0.0], 102: [-1.0, 0.0]},
    )

    assert [item["id"] for item in ranked] == [101, 102]
    assert ranked[0]["score"] == 53.2
    assert ranked[1]["score"] == 46.8
    assert diagnostics["qualified_features"] == 0
    assert diagnostics["semantic_evidence_books"] == 12
    assert diagnostics["semantic_adjusted_candidates"] == 2


def test_mature_history_learns_empirical_bayes_era_and_diminishing_subjects():
    events = []
    for index in range(10):
        events.append(
            {
                **interaction(index + 1, "save", f"Unique save {index}"),
                "release_date": "2025-05-01",
                "first_publication_year": 2025,
                "genres": ["Time travel", "Speculative", "Audiobooks", "Fiction literature"],
            }
        )
    for index in range(10):
        events.append(
            {
                **interaction(index + 11, "reject", f"Unique reject {index}"),
                "release_date": "1932-01-01",
                "first_publication_year": 1932,
                "genres": [f"Unique reject {index}", "Audiobooks"],
            }
        )

    candidates = [
        {
            **candidate(201, "Unseen genre", 50),
            "release_date": "1925-01-01",
            "first_publication_year": 1925,
            "genres": ["Audiobooks", "Fiction literature"],
        },
        {
            **candidate(202, "Time travel", 50),
            "release_date": "2026-01-01",
            "first_publication_year": 2026,
            "genres": ["Time travel", "Speculative", "Audiobooks"],
        },
    ]

    ranked, diagnostics = personalize_recommendations(candidates, events, now=NOW)

    assert diagnostics["applied"] is True
    assert diagnostics["observed_books"] == 20
    assert [item["id"] for item in ranked] == [202, 201]
    assert ranked[0]["score"] > 50
    assert ranked[1]["score"] < 50
    assert any("publication era" in text for text in ranked[1]["explanation"])


def test_mature_semantic_pooling_uses_asymmetric_positive_floor():
    events = []
    vectors = {}
    for index in range(10):
        saved = interaction(index + 1, "save", f"Saved topic {index}")
        rejected = interaction(index + 11, "reject", f"Rejected topic {index}")
        events.extend((saved, rejected))
        vectors[index + 1] = [1.0, 0.0]
        vectors[index + 11] = [0.0, 1.0]

    # Candidate 301 has cosine 0.48 with positive seeds (< 0.52 positive floor -> ignored)
    # Candidate 302 has cosine 0.48 with negative seeds (>= 0.45 negative floor -> penalized)
    candidates = [
        candidate(301, "Unseen A", 50),
        candidate(302, "Unseen B", 50),
    ]
    cand_vectors = {
        301: [0.48, -0.877268],
        302: [-0.877268, 0.48],
    }

    ranked, diagnostics = personalize_recommendations(
        candidates,
        events,
        now=NOW,
        interaction_vectors=vectors,
        candidate_vectors=cand_vectors,
    )

    by_id = {item["id"]: item for item in ranked}
    assert by_id[301]["score"] == 50
    assert by_id[302]["score"] < 50
    assert diagnostics["semantic_evidence_books"] == 20


def _scalar_reference_semantic_adjustments(
    observations,
    recommendations,
    candidate_vectors,
):
    """Reference per-candidate loop matching the pre-batched implementation."""

    if not candidate_vectors:
        return {}, 0
    vector_observations = [
        item for item in observations if item.get("vector") is not None
    ]
    if not vector_observations:
        return {}, 0
    dimensions = int(np.asarray(vector_observations[0]["vector"]).size)
    vector_observations = [
        item
        for item in vector_observations
        if np.asarray(item["vector"]).size == dimensions
    ]
    if len(vector_observations) < 2:
        return {}, len(vector_observations)
    with np.errstate(over="ignore", invalid="ignore"):
        reference = np.stack(
            [np.asarray(item["vector"], dtype=np.float32) for item in vector_observations]
        )
        norms = np.linalg.norm(reference, axis=1, keepdims=True)
        reference = np.divide(
            reference, norms, out=np.zeros_like(reference), where=norms != 0
        )
        valid = np.linalg.norm(reference, axis=1) > 0
    reference = reference[valid]
    vector_observations = [
        item for item, keep in zip(vector_observations, valid) if keep
    ]
    if len(vector_observations) < ip._SEMANTIC_MIN_OBSERVATIONS:
        return {}, len(vector_observations)

    labels = np.asarray(
        [item["label"] for item in vector_observations], dtype=np.float64
    )
    base_weights = np.asarray(
        [item["weight"] for item in vector_observations], dtype=np.float64
    )
    total_weight = float(base_weights.sum())
    if total_weight < ip.MIN_WEIGHTED_EVIDENCE:
        return {}, len(vector_observations)
    global_rate = float((base_weights @ labels + 1.0) / (total_weight + 2.0))
    mature_semantics = len(vector_observations) >= ip._MATURE_OBSERVATION_THRESHOLD
    adjustments = {}
    for item in recommendations:
        if item.get("status") != "recommended":
            continue
        try:
            candidate_id = int(item["id"])
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        raw_vector = candidate_vectors.get(candidate_id)
        if raw_vector is None or isinstance(raw_vector, (str, bytes)):
            continue
        with np.errstate(over="ignore", invalid="ignore"):
            try:
                vector = np.asarray(raw_vector, dtype=np.float32)
            except (TypeError, ValueError, OverflowError):
                continue
            if (
                vector.ndim != 1
                or vector.size != dimensions
                or not np.isfinite(vector).all()
            ):
                continue
            norm = float(np.linalg.norm(vector))
            if not norm or not np.isfinite(norm):
                continue
            similarities = (reference @ (vector / norm)).astype(np.float64)
        if mature_semantics:
            pos_local = (labels == 1.0) & (similarities >= ip._SEMANTIC_POSITIVE_FLOOR)
            neg_local = (labels == 0.0) & (similarities >= ip._SEMANTIC_SIMILARITY_FLOOR)
            local = pos_local | neg_local
            if not np.any(local):
                continue
            local_weights = np.zeros_like(similarities)
            if np.any(pos_local):
                pos_rel = (similarities[pos_local] - ip._SEMANTIC_POSITIVE_FLOOR) / (
                    1.0 - ip._SEMANTIC_POSITIVE_FLOOR
                )
                local_weights[pos_local] = base_weights[pos_local] * (pos_rel ** 2)
            if np.any(neg_local):
                neg_rel = (similarities[neg_local] - ip._SEMANTIC_SIMILARITY_FLOOR) / (
                    1.0 - ip._SEMANTIC_SIMILARITY_FLOOR
                )
                local_weights[neg_local] = base_weights[neg_local] * neg_rel
            w_tot = float(local_weights[local].sum())
            w_pos = float(local_weights[local] @ labels[local])
            prior_weight = ip._SEMANTIC_MATURE_PRIOR_WEIGHT
            max_adj = ip._MAX_MATURE_SEMANTIC_ADJUSTMENT
        else:
            local = similarities >= ip._SEMANTIC_SIMILARITY_FLOOR
            if not np.any(local):
                continue
            rel_sim = (similarities[local] - ip._SEMANTIC_SIMILARITY_FLOOR) / (
                1.0 - ip._SEMANTIC_SIMILARITY_FLOOR
            )
            local_weights = base_weights[local] * rel_sim
            w_tot = float(local_weights.sum())
            w_pos = float(local_weights @ labels[local])
            prior_weight = ip._SEMANTIC_PRIOR_WEIGHT
            max_adj = ip._MAX_SEMANTIC_ADJUSTMENT
        if w_tot <= 0.0:
            continue
        posterior_rate = (w_pos + prior_weight * global_rate) / (w_tot + prior_weight)
        delta = posterior_rate - global_rate
        scaled = max(-max_adj, min(max_adj, max_adj * (delta / ip._FEATURE_RATE_SCALE)))
        if abs(scaled) >= 0.05:
            adjustments[candidate_id] = scaled
    return adjustments, len(vector_observations)


def test_batched_semantic_adjustments_parity_across_slices_early_and_mature(monkeypatch):
    rng = np.random.default_rng(20260924)
    dimensions = 768
    anchors = rng.standard_normal((8, dimensions)).astype(np.float32)

    for obs_count in (14, 28):
        events = []
        interaction_vectors = {}
        event_choices = ("save", "reject", "librarr_import", "read")
        for idx in range(obs_count):
            cid = idx + 1
            kind = event_choices[idx % len(event_choices)]
            rating = 5 if (kind == "read" and idx % 2 == 0) else (1 if kind == "read" else None)
            events.append(
                interaction(
                    cid,
                    kind,
                    f"Distinct seed topic {obs_count}-{idx}",
                    value=rating,
                    days_ago=(idx * 17) % 300,
                )
            )
            vec = anchors[idx % 8] + 0.35 * rng.standard_normal(dimensions).astype(np.float32)
            interaction_vectors[cid] = np.frombuffer(vec.tobytes(), dtype=np.float32)

        # 1,100 candidates spans 3 batches of _SEMANTIC_BATCH_SIZE (512 + 512 + 76)
        recommendations = []
        candidate_vectors = {}
        for c in range(1, 1_101):
            cid = 10_000 + c
            status = "saved" if c % 45 == 0 else "recommended"
            conf = 0.0 if c % 90 == 0 else round(0.35 + (c % 7) * 0.1, 2)
            base_score = 55.0 - (c % 25) * 0.2
            recommendations.append(
                candidate(
                    cid,
                    f"Unseen candidate topic {c}",
                    base_score,
                    status=status,
                    confidence=conf,
                )
            )
            raw = anchors[c % 8] + 0.4 * rng.standard_normal(dimensions).astype(np.float32)
            if c % 11 == 0:
                candidate_vectors[cid] = raw.astype(np.float64).tolist()
            elif c % 7 == 0:
                candidate_vectors[cid] = raw.astype(np.float64)
            else:
                candidate_vectors[cid] = np.frombuffer(raw.tobytes(), dtype=np.float32)

        observations = _latest_observations(
            events, now=NOW, interaction_vectors=interaction_vectors
        )
        expected_adj, expected_books = _scalar_reference_semantic_adjustments(
            observations, recommendations, candidate_vectors
        )
        actual_adj, actual_books = ip._learn_semantic_adjustments(
            observations, recommendations, candidate_vectors
        )

        assert actual_books == expected_books == obs_count
        assert actual_adj.keys() == expected_adj.keys()
        assert len(actual_adj) > 500
        for cid, expected_val in expected_adj.items():
            assert abs(actual_adj[cid] - expected_val) <= 5e-6

        actual_ranked, actual_diag = personalize_recommendations(
            recommendations,
            events,
            now=NOW,
            interaction_vectors=interaction_vectors,
            candidate_vectors=candidate_vectors,
        )
        with monkeypatch.context() as mp:
            mp.setattr(
                ip, "_learn_semantic_adjustments", _scalar_reference_semantic_adjustments
            )
            expected_ranked, expected_diag = personalize_recommendations(
                recommendations,
                events,
                now=NOW,
                interaction_vectors=interaction_vectors,
                candidate_vectors=candidate_vectors,
            )

        assert [item["id"] for item in actual_ranked] == [
            item["id"] for item in expected_ranked
        ]
        assert [item["score"] for item in actual_ranked] == [
            item["score"] for item in expected_ranked
        ]
        assert [item["explanation"] for item in actual_ranked] == [
            item["explanation"] for item in expected_ranked
        ]
        assert actual_diag == expected_diag


def test_semantic_adjustments_skip_invalid_vectors_and_preserve_edge_cases():
    events = []
    interaction_vectors = {}
    for idx in range(6):
        events.append(interaction(idx + 1, "save", f"Saved edge {idx}"))
        events.append(interaction(idx + 7, "reject", f"Rejected edge {idx}"))
        interaction_vectors[idx + 1] = np.array([1.0, 0.0, 0.0], dtype=np.float32)
        interaction_vectors[idx + 7] = np.array([0.0, 1.0, 0.0], dtype=np.float32)

    recommendations = [
        # Non-recommended status sharing an ID with a later recommended candidate
        candidate(501, "Saved shadow", 50, status="saved"),
        candidate(501, "Valid float32 buffer", 50),
        # Duplicate recommended candidate ID
        candidate(502, "Duplicate first", 50),
        candidate(502, "Duplicate second", 49),
        # Python tuple and float64 vectors
        candidate(503, "Python tuple vector", 50),
        candidate(504, "Float64 array vector", 50),
        # Non-recommended status standalone
        candidate(505, "Rejected status", 50, status="rejected"),
        # Invalid candidate IDs
        {**candidate(0, "Missing ID", 50), "id": None},
        {k: v for k, v in candidate(0, "Omitted ID", 50).items() if k != "id"},
        {**candidate(0, "String ID", 50), "id": "not-an-int"},
        {**candidate(0, "Inf ID", 50), "id": float("inf")},
        # Missing vector, mismatched dimensions, non-1D, non-numeric
        candidate(510, "Missing vector", 50),
        candidate(511, "Too short list", 50),
        candidate(512, "Too long float32", 50),
        candidate(513, "2D float32", 50),
        candidate(514, "Non-numeric list", 50),
        candidate(515, "String sequence", 50),
        # Zero norm, subnormal underflow, NaN, Inf, float64->float32 overflow, float32 norm overflow
        candidate(520, "Zero vector", 50),
        candidate(521, "Subnormal zero norm", 50),
        candidate(522, "NaN entry", 50),
        candidate(523, "Inf entry", 50),
        candidate(524, "Float64 overflow", 50),
        candidate(525, "Float32 norm overflow", 50),
        # Zero neighbor weight: orthogonal and exact similarity floor (0.45)
        candidate(530, "Orthogonal zero weight", 50),
        candidate(531, "Exact floor boundary", 50),
    ]
    exact_floor_z = float(np.sqrt(1.0 - ip._SEMANTIC_SIMILARITY_FLOOR ** 2))
    candidate_vectors = {
        501: np.frombuffer(
            np.array([1.0, 0.0, 0.0], dtype=np.float32).tobytes(), dtype=np.float32
        ),
        502: [0.0, 1.0, 0.0],
        503: (1.0, 0.1, 0.0),
        504: np.array([0.1, 1.0, 0.0], dtype=np.float64),
        505: np.array([1.0, 0.0, 0.0], dtype=np.float32),
        511: [1.0, 0.0],
        512: np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float32),
        513: np.array([[1.0, 0.0, 0.0]], dtype=np.float32),
        514: ["bad", "vec", "tor"],
        515: "abc",
        520: np.zeros(3, dtype=np.float32),
        521: np.array([1e-25, 0.0, 0.0], dtype=np.float32),
        522: np.array([np.nan, 1.0, 0.0], dtype=np.float32),
        523: np.array([np.inf, 1.0, 0.0], dtype=np.float32),
        524: np.array([1e309, 1.0, 0.0], dtype=np.float64),
        525: np.array([2e20, 2e20, 0.0], dtype=np.float32),
        530: np.array([0.0, 0.0, 1.0], dtype=np.float32),
        531: np.array([ip._SEMANTIC_SIMILARITY_FLOOR, 0.0, exact_floor_z], dtype=np.float32),
    }

    observations = _latest_observations(
        events, now=NOW, interaction_vectors=interaction_vectors
    )
    actual_adj, actual_books = ip._learn_semantic_adjustments(
        observations, recommendations, candidate_vectors
    )
    expected_adj, expected_books = _scalar_reference_semantic_adjustments(
        observations, recommendations, candidate_vectors
    )

    assert actual_books == expected_books == 12
    assert set(actual_adj) == {501, 502, 503, 504}
    assert actual_adj.keys() == expected_adj.keys()
    for cid in expected_adj:
        assert abs(actual_adj[cid] - expected_adj[cid]) <= 5e-6

    ranked, diagnostics = personalize_recommendations(
        recommendations,
        events,
        now=NOW,
        interaction_vectors=interaction_vectors,
        candidate_vectors=candidate_vectors,
    )
    dup_scores = [
        item["score"]
        for item in ranked
        if item.get("id") == 502 and item.get("status") == "recommended"
    ]
    assert len(dup_scores) == 2
    assert dup_scores[0] < 50 and dup_scores[1] < 49
    # 501, two copies of 502, 503, and 504 are adjusted; all invalid/skipped remain untouched.
    assert diagnostics["semantic_adjusted_candidates"] == 5

    # Single-class observation sets (all saves and all rejects, early and mature)
    for count in (12, 22):
        for event_type in ("save", "reject"):
            single_events = [
                interaction(i + 1, event_type, f"Single {event_type} {i}")
                for i in range(count)
            ]
            single_vecs = {
                i + 1: np.array([1.0, 0.05 * (i % 3)], dtype=np.float32)
                for i in range(count)
            }
            single_obs = _latest_observations(
                single_events, now=NOW, interaction_vectors=single_vecs
            )
            single_cands = [
                candidate(601, "Aligned", 50),
                candidate(602, "Opposite", 50),
            ]
            single_cand_vecs = {
                601: [1.0, 0.0],
                602: [-1.0, 0.0],
            }
            act_single, act_n = ip._learn_semantic_adjustments(
                single_obs, single_cands, single_cand_vecs
            )
            exp_single, exp_n = _scalar_reference_semantic_adjustments(
                single_obs, single_cands, single_cand_vecs
            )
            assert act_n == exp_n == count
            assert act_single.keys() == exp_single.keys() == {601}
            assert abs(act_single[601] - exp_single[601]) <= 5e-6
            assert (act_single[601] > 0) is (event_type == "save")


def test_mixed_punctuation_subject_casing_preserved_in_explanation():
    events = [interaction(i, "save", "Sci-Fi & Fantasy") for i in range(1, 7)]
    events.extend(interaction(6 + i, "reject", "Historical Mystery") for i in range(1, 7))
    ranked, diagnostics = personalize_recommendations(
        [
            candidate(401, "Sci-Fi & Fantasy", 50),
            candidate(402, "Historical Mystery", 50),
        ],
        events,
        now=NOW,
    )
    assert diagnostics["applied"] is True
    by_id = {item["id"]: item for item in ranked}
    assert "subject Sci-Fi & Fantasy" in by_id[401]["explanation"][-1]
    assert "subject Historical Mystery" in by_id[402]["explanation"][-1]


def test_lowercase_genres_and_missing_display_map_entries_never_fall_back_to_lowercase(monkeypatch):
    events = [interaction(i, "save", "solar myth") for i in range(1, 7)]
    events.extend(interaction(6 + i, "reject", "dark thriller") for i in range(1, 7))
    ranked, diagnostics = personalize_recommendations(
        [candidate(410, "solar myth", 50)],
        events,
        now=NOW,
    )
    assert diagnostics["applied"] is True
    assert "subject Solar myth" in ranked[0]["explanation"][-1]
    assert "subject solar myth" not in ranked[0]["explanation"][-1]

    monkeypatch.setattr(ip, "subject_display_map", lambda *_, **__: {})
    ranked_fallback, _ = personalize_recommendations(
        [candidate(411, "solar myth", 50)],
        events,
        now=NOW,
    )
    assert "subject Solar myth" in ranked_fallback[0]["explanation"][-1]
    assert "subject solar myth" not in ranked_fallback[0]["explanation"][-1]


def test_recommendation_list_normalizes_legacy_stored_explanations(tmp_path, monkeypatch):
    from afterword_engine.config import settings
    from afterword_engine.database import initialize, transaction
    from afterword_engine.main import recommendation_list

    monkeypatch.setattr(settings, "db", str(tmp_path / "legacy-explanations.db"))
    initialize(seed_demo=False)
    legacy_explanation = json.dumps(
        [
            'Similar to "Dune" (5★)',
            "Adjusted +1.8 from your publication-era pattern on held-out ratings",
            "Raised using books you saved, imported, or positively rated (subject sci fi, author frank herbert)",
            "From Curated Shelf",
        ]
    )
    with transaction() as con:
        source_id = con.execute(
            "INSERT INTO sources(name, url, kind, enabled) VALUES('Curated Shelf', 'https://example.com', 'rss', 1)"
        ).lastrowid
        for cid, status in [(1, "saved"), (2, "rejected"), (3, "maybe_later")]:
            con.execute(
                "INSERT INTO candidates(id, source_id, title, author, genres, score, explanation, status, normalized_key) "
                "VALUES(?, ?, ?, 'Frank Herbert', ?, 84.0, ?, ?, ?)",
                (
                    cid,
                    source_id,
                    f"Book {cid}",
                    json.dumps(["Sci-Fi"]),
                    legacy_explanation,
                    status,
                    f"book-{cid}|frank-herbert",
                ),
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted', metadata_confidence=1.0 WHERE candidate_id=?",
                (cid,),
            )
        con.execute("INSERT INTO feedback(candidate_id, action) VALUES(2, 'reject')")

    saved_items = recommendation_list(status="saved")
    decision_items = recommendation_list(status="decisions")
    assert len(saved_items) == 1
    assert len(decision_items) == 2
    for item in [*saved_items, *decision_items]:
        joined = " ".join(item["explanation"])
        assert "held-out ratings" not in joined
        assert "imported" not in joined
        assert "subject sci fi" not in joined
        assert "shortlisted, added to Librarr, or rated highly" in joined
        assert "subject Sci-Fi" in joined
        assert "author Frank Herbert" in joined
        assert "Matches a publication era you tend to rate highly" in joined


def test_catalog_work_date_precedence_drives_intended_era_personalization_via_release_date():
    """Live era features consume only verified first_publication_year while legacy_author_keys preserves archived replay."""
    from afterword_engine.interaction_personalization import _book_features

    verified_classic_reprint = {
        **candidate(401, "Mystery", 50),
        "release_date": "2025-02-04",
        "first_publication_year": 1934,
        "date_kind": "day",
        "genres": [],
    }
    unverified_reprint_only = {
        **candidate(401, "Mystery", 50),
        "release_date": "2025-02-04",
        "date_kind": "day",
        "genres": [],
    }
    verified_contemporary = {
        **candidate(402, "Mystery", 50),
        "release_date": "2025-05-01",
        "first_publication_year": 2025,
        "date_kind": "day",
        "genres": [],
    }

    assert "era:pre_1950" in _book_features(verified_classic_reprint)
    assert "era:2020_plus" not in _book_features(verified_classic_reprint)
    assert not any(
        key.startswith("era:") for key in _book_features(unverified_reprint_only)
    )
    assert "era:2020_plus" in _book_features(
        unverified_reprint_only, legacy_author_keys=True
    )
    assert "era:2020_plus" in _book_features(verified_contemporary)

    events = []
    for index in range(10):
        events.append({
            **interaction(index + 1, "save", f"Unique contemporary {index}"),
            "release_date": "2025-05-01",
            "first_publication_year": 2025,
        })
    for index in range(10):
        events.append({
            **interaction(index + 11, "reject", f"Unique classic {index}"),
            "release_date": "1934-01-01",
            "first_publication_year": 1934,
        })

    ranked, diagnostics = personalize_recommendations(
        [verified_classic_reprint, verified_contemporary],
        events,
        now=NOW,
    )
    unverified_ranked, _ = personalize_recommendations(
        [unverified_reprint_only, verified_contemporary],
        events,
        now=NOW,
    )

    assert diagnostics["applied"] is True
    by_id = {item["id"]: item for item in ranked}
    unverified_by_id = {item["id"]: item for item in unverified_ranked}
    assert [item["id"] for item in ranked] == [402, 401]
    assert by_id[402]["score"] > 50
    assert by_id[401]["score"] < 50
    assert unverified_by_id[401]["score"] == 50
    assert any("publication era" in text for text in by_id[401]["explanation"])
    assert any("publication era" in text for text in by_id[402]["explanation"])
    assert not any(
        "publication era" in text for text in unverified_by_id[401]["explanation"]
    )


def _eager_reference_observations(events, *, now, interaction_vectors=None):
    """Reference implementation matching the original sort-then-overwrite loop."""

    def legacy_order(event):
        occurred = event_reversals.parse_event_datetime(event.get("occurred_at"))
        timestamp = occurred.timestamp() if occurred else float("-inf")
        try:
            event_id = int(event.get("id") or 0)
        except (TypeError, ValueError):
            event_id = 0
        return timestamp, event_id

    latest = {}
    ordered = sorted((dict(item) for item in events), key=legacy_order)
    for event in ordered:
        event_type = str(event.get("event_type") or "").casefold()
        if event_type not in {
            "save",
            "reject",
            "maybe_later",
            "restore",
            "read",
            "librarr_import",
        }:
            continue
        identity = ip.book_identity(event.get("title", ""), event.get("author", ""))
        if identity == "\x1f":
            continue
        label, reliability = ip._event_label(event)
        occurred = event_reversals.parse_event_datetime(event.get("occurred_at"))
        try:
            candidate_id = int(event.get("candidate_id"))
        except (TypeError, ValueError):
            candidate_id = 0
        latest[identity] = {
            "identity": identity,
            "candidate_id": candidate_id,
            "label": label,
            "reliability": reliability,
            "occurred_at": occurred,
            "features": ip._book_features(event),
            "vector": (interaction_vectors or {}).get(candidate_id),
        }

    observations = []
    for item in latest.values():
        if item["label"] is None or not item["features"]:
            continue
        occurred = item["occurred_at"]
        age_days = max(0.0, (now - occurred).total_seconds() / 86_400) if occurred else 0.0
        weight = item["reliability"] * (0.5 ** (age_days / ip.DECAY_HALF_LIFE_DAYS))
        if weight < 0.05:
            continue
        item["weight"] = weight
        observations.append(item)
    return observations


def test_latest_observations_tie_breaking_and_exact_insertion_order():
    ts_early = (NOW - timedelta(days=5)).isoformat()
    ts_mid = (NOW - timedelta(days=3)).isoformat()
    ts_late = (NOW - timedelta(days=1)).isoformat()

    # Book A has an earliest event at ts_early (setting its insertion position first)
    # and a later update at ts_late that wins despite a smaller id and earlier input slot.
    # Book B ties on occurred_at (ts_mid) and breaks the tie via higher integer id.
    # Book C ties on both occurred_at (missing -> -inf) and id (invalid -> 0), so
    # input order breaks the tie.
    # Book D has a dated event that supersedes an undated event with a larger id.
    events = [
        {
            "id": 2,
            "candidate_id": 11,
            "event_type": "save",
            "value": None,
            "occurred_at": ts_late,
            "title": "Chronicle Alpha",
            "author": "Author Alpha",
            "genres": ["Solar myth"],
        },
        {
            "id": 99,
            "candidate_id": 10,
            "event_type": "reject",
            "value": None,
            "occurred_at": ts_early,
            "title": "Chronicle Alpha (Unabridged)",
            "author": "Author Alpha",
            "genres": ["Dark thriller"],
        },
        {
            "id": 50,
            "candidate_id": 21,
            "event_type": "reject",
            "value": None,
            "occurred_at": ts_mid,
            "title": "Chronicle Beta",
            "author": "Author Beta",
            "genres": ["Dark thriller"],
        },
        {
            "id": 10,
            "candidate_id": 20,
            "event_type": "save",
            "value": None,
            "occurred_at": ts_mid,
            "title": "Chronicle Beta",
            "author": "Author Beta",
            "genres": ["Solar myth"],
        },
        {
            "id": "not-an-int",
            "candidate_id": "bad-candidate",
            "event_type": "reject",
            "value": None,
            "occurred_at": "not-a-timestamp",
            "title": "Chronicle Gamma",
            "author": "Author Gamma",
            "genres": ["Dark thriller"],
        },
        {
            "id": None,
            "candidate_id": 31,
            "event_type": "save",
            "value": None,
            "occurred_at": None,
            "title": "Chronicle Gamma",
            "author": "Author Gamma",
            "genres": ["Solar myth"],
        },
        {
            "id": 5,
            "candidate_id": 41,
            "event_type": "librarr_import",
            "value": None,
            "occurred_at": ts_mid,
            "title": "Chronicle Delta",
            "author": "Author Delta",
            "genres": ["Solar myth"],
        },
        {
            "id": 500,
            "candidate_id": 40,
            "event_type": "reject",
            "value": None,
            "occurred_at": "",
            "title": "Chronicle Delta",
            "author": "Author Delta",
            "genres": ["Dark thriller"],
        },
    ]
    vectors = {11: [1.0, 0.0], 21: [0.0, 1.0, 0.0], 31: [1.0, 1.0], 41: [0.5, 0.5]}

    expected = _eager_reference_observations(
        events, now=NOW, interaction_vectors=vectors
    )
    actual = _latest_observations(events, now=NOW, interaction_vectors=vectors)

    assert actual == expected
    # Minimum keys sort undated books (Gamma, Delta) before dated books (Alpha, Beta),
    # preserving the exact reference vector order consumed by _learn_semantic_adjustments.
    assert [item["candidate_id"] for item in actual] == [31, 41, 11, 21]
    assert [item["label"] for item in actual] == [1.0, 1.0, 1.0, 0.0]


def test_latest_observations_parses_datetime_once_and_skips_inactive_features(
    monkeypatch,
):
    parse_calls = 0
    feature_titles = []
    original_parse = event_reversals.parse_event_datetime
    original_features = ip._book_features

    def counting_parse(value):
        nonlocal parse_calls
        parse_calls += 1
        return original_parse(value)

    def counting_features(item):
        feature_titles.append(item.get("title"))
        return original_features(item)

    monkeypatch.setattr(event_reversals, "parse_event_datetime", counting_parse)
    monkeypatch.setattr(ip, "_book_features", counting_features)

    events = [
        # Superseded earlier actions for Active Book 1
        interaction(1, "save", "Solar myth", days_ago=10),
        {
            **interaction(2, "reject", "Solar myth", days_ago=5),
            "title": "Interaction book 1",
            "author": "Writer 1",
        },
        {
            **interaction(3, "save", "Solar myth", days_ago=1),
            "title": "Interaction book 1",
            "author": "Writer 1",
        },
        # Neutral latest actions clearing older signals (maybe_later, restore, unrated read, 3-star read)
        interaction(4, "save", "Solar myth", days_ago=8),
        {
            **interaction(5, "maybe_later", "Solar myth", days_ago=2),
            "title": "Interaction book 4",
            "author": "Writer 4",
        },
        interaction(6, "reject", "Dark thriller", days_ago=8),
        {
            **interaction(7, "restore", "Dark thriller", days_ago=2),
            "title": "Interaction book 6",
            "author": "Writer 6",
        },
        interaction(8, "save", "Solar myth", days_ago=8),
        {
            **interaction(9, "read", "Solar myth", value=None, days_ago=2),
            "title": "Interaction book 8",
            "author": "Writer 8",
        },
        interaction(10, "save", "Solar myth", days_ago=8),
        {
            **interaction(11, "read", "Solar myth", value=3, days_ago=2),
            "title": "Interaction book 10",
            "author": "Writer 10",
        },
        # Decayed winner (weight < 0.05)
        interaction(12, "save", "Solar myth", days_ago=4_000),
        # Active surviving winner 2
        interaction(13, "read", "Dark thriller", value=1, days_ago=3),
        # Ineligible event type and empty book identity
        interaction(14, "visible", "Solar myth", days_ago=0),
        {
            "id": 15,
            "candidate_id": 15,
            "event_type": "save",
            "value": None,
            "occurred_at": NOW.isoformat(),
            "title": "",
            "author": "",
            "genres": ["Solar myth"],
        },
    ]

    observations = _latest_observations(events, now=NOW)

    # 13 eligible events with non-empty book_identity -> each parsed once.
    assert parse_calls == 13
    # Only the 2 active surviving winners extract book features.
    assert feature_titles == ["Interaction book 1", "Interaction book 13"]
    assert [item["candidate_id"] for item in observations] == [3, 13]


def test_latest_observations_accepts_sqlite_rows_and_preserves_personalization():
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    con.execute(
        "CREATE TABLE events ("
        "id TEXT, candidate_id TEXT, event_type TEXT, value REAL, "
        "occurred_at TEXT, title TEXT, author TEXT, genres TEXT, release_date TEXT"
        ")"
    )
    raw_events = split_preference_events(count=7)
    # Add duplicates, invalid ids, and a neutral override to exercise row conversion.
    rows_to_insert = [
        (
            str(item["id"]),
            str(item["candidate_id"]),
            item["event_type"],
            item["value"],
            item["occurred_at"],
            item["title"],
            item["author"],
            '["' + item["genres"][0] + '"]',
            "2024-06-01",
        )
        for item in raw_events
    ]
    rows_to_insert.extend(
        [
            (
                "99",
                "1",
                "maybe_later",
                None,
                (NOW + timedelta(minutes=1)).isoformat(),
                "Interaction book 1",
                "Writer 1",
                '["Solar myth"]',
                "2024-06-01",
            ),
            (
                "invalid-id",
                "invalid-candidate",
                "save",
                None,
                None,
                "Undated Book",
                "Undated Writer",
                '["Solar myth"]',
                "2024-06-01",
            ),
        ]
    )
    con.executemany("INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?)", rows_to_insert)
    sqlite_rows = con.execute("SELECT * FROM events").fetchall()

    expected_obs = _eager_reference_observations(sqlite_rows, now=NOW)
    actual_obs = _latest_observations(sqlite_rows, now=NOW)
    assert actual_obs == expected_obs
    assert any(item["candidate_id"] == 0 for item in actual_obs)

    candidates = [
        candidate(101, "Dark thriller", 50),
        candidate(102, "Solar myth", 49),
    ]
    ranked_from_rows, diag_from_rows = personalize_recommendations(
        candidates, sqlite_rows, now=NOW
    )
    ranked_from_dicts, diag_from_dicts = personalize_recommendations(
        candidates, [dict(r) for r in sqlite_rows], now=NOW
    )
    assert ranked_from_rows == ranked_from_dicts
    assert diag_from_rows == diag_from_dicts
    assert diag_from_rows["applied"] is True
    con.close()


def test_five_thousand_events_equivalence_and_speedup():
    event_types = ("save", "reject", "maybe_later", "restore", "read", "librarr_import")
    events = []
    vectors = {}
    for index in range(1, MAX_INTERACTION_EVENTS + 1):
        book_num = (index % 1_600) + 1
        event_type = event_types[index % len(event_types)]
        value = (index % 5) + 1 if event_type == "read" else None
        days_ago = 3_500 if (book_num % 10 == 0) else (MAX_INTERACTION_EVENTS - index) / 24.0
        events.append(
            {
                "id": index,
                "candidate_id": book_num,
                "event_type": event_type,
                "value": value,
                "occurred_at": (NOW - timedelta(days=days_ago)).isoformat(),
                "title": f"Benchmark Chronicle {book_num}",
                "author": f"Benchmark Author {book_num % 250}",
                "genres": json.dumps(
                    [
                        f"813.54 Topic {book_num % 30}",
                        "Fiction",
                        f"Subgenre {(book_num * 7) % 40}",
                    ]
                ),
                "release_date": f"{1945 + (book_num % 82)}-03-15",
            }
        )
        if book_num not in vectors:
            vectors[book_num] = [1.0 if (book_num % 2 == 0) else -1.0, 0.25]

    candidates = [
        {
            **candidate(10_000 + c, f"Topic {c % 30}", 60.0 - c * 0.1),
            "author": f"Benchmark Author {c % 250}",
            "release_date": f"{1950 + (c % 75)}-01-01",
        }
        for c in range(1, 51)
    ]
    cand_vectors = {10_000 + c: [1.0, 0.2] for c in range(1, 51)}

    expected_obs = _eager_reference_observations(
        events, now=NOW, interaction_vectors=vectors
    )
    actual_obs = _latest_observations(
        events, now=NOW, interaction_vectors=vectors
    )
    assert actual_obs == expected_obs

    # Count calls instead of time: a shared CI runner makes timings too noisy.
    def call_count(function) -> int:
        profile = cProfile.Profile()
        profile.runcall(function, events, now=NOW, interaction_vectors=vectors)
        return pstats.Stats(profile).total_calls

    eager_calls = call_count(_eager_reference_observations)
    deferred_calls = call_count(_latest_observations)
    assert deferred_calls < eager_calls * 0.9, (deferred_calls, eager_calls)

    original_fn = ip._latest_observations
    ip._latest_observations = _eager_reference_observations
    try:
        expected_ranked, expected_diag = personalize_recommendations(
            candidates,
            events,
            now=NOW,
            interaction_vectors=vectors,
            candidate_vectors=cand_vectors,
        )
    finally:
        ip._latest_observations = original_fn

    actual_ranked, actual_diag = personalize_recommendations(
        candidates,
        events,
        now=NOW,
        interaction_vectors=vectors,
        candidate_vectors=cand_vectors,
    )
    assert actual_ranked == expected_ranked
    assert actual_diag == expected_diag


def test_same_day_read_end_of_day_override_and_next_day_restore():
    events = [
        # Same-day afternoon save overridden by day-precision 1-star read without rated_at
        {
            "id": 1,
            "candidate_id": 10,
            "event_type": "save",
            "value": None,
            "occurred_at": "2026-09-24T14:00:00+00:00",
            "title": "Afternoon Shortlist",
            "author": "Author One",
            "genres": ["Solar myth"],
        },
        {
            "id": 2,
            "candidate_id": 10,
            "event_type": "read",
            "value": 1.0,
            "occurred_at": "2026-09-24",
            "metadata": json.dumps({"read_source": "manual_history", "time_precision": "day"}),
            "title": "Afternoon Shortlist",
            "author": "Author One",
            "genres": ["Solar myth"],
        },
        # Same-day afternoon librarr_import overridden by day-precision 1-star read (even with lower event id)
        {
            "id": 3,
            "candidate_id": 20,
            "event_type": "read",
            "value": 1.0,
            "occurred_at": "2026-09-24",
            "metadata": None,
            "title": "Afternoon Acquisition",
            "author": "Author Two",
            "genres": ["Dark thriller"],
        },
        {
            "id": 4,
            "candidate_id": 20,
            "event_type": "librarr_import",
            "value": None,
            "occurred_at": "2026-09-24T14:00:00Z",
            "title": "Afternoon Acquisition",
            "author": "Author Two",
            "genres": ["Dark thriller"],
        },
        # Restore on day D + 1 still overrides a day-precision read on day D
        {
            "id": 5,
            "candidate_id": 30,
            "event_type": "read",
            "value": 1.0,
            "occurred_at": "2026-09-23",
            "metadata": json.dumps({"read_source": "goodreads_csv", "time_precision": "day"}),
            "title": "Restored Next Day",
            "author": "Author Three",
            "genres": ["Solar myth"],
        },
        {
            "id": 6,
            "candidate_id": 30,
            "event_type": "restore",
            "value": None,
            "occurred_at": "2026-09-24T00:00:00+00:00",
            "title": "Restored Next Day",
            "author": "Author Three",
            "genres": ["Solar myth"],
        },
        # Partial YYYY-MM read without rated_at stays at 2026-09-01T00:00:00Z (not promoted to end-of-day)
        {
            "id": 7,
            "candidate_id": 40,
            "event_type": "read",
            "value": 1.0,
            "occurred_at": "2026-09",
            "metadata": json.dumps({"read_source": "goodreads_csv", "time_precision": "day"}),
            "title": "Partial Month Read",
            "author": "Author Four",
            "genres": ["Solar myth"],
        },
        {
            "id": 8,
            "candidate_id": 40,
            "event_type": "restore",
            "value": None,
            "occurred_at": "2026-09-01T14:00:00+00:00",
            "title": "Partial Month Read",
            "author": "Author Four",
            "genres": ["Solar myth"],
        },
    ]

    observations = _latest_observations(
        events, now=datetime(2026, 9, 25, 0, 0, tzinfo=UTC)
    )
    by_candidate = {item["candidate_id"]: item for item in observations}

    assert set(by_candidate) == {10, 20}
    assert by_candidate[10]["label"] == 0.0
    assert by_candidate[20]["label"] == 0.0
    assert 30 not in by_candidate
    assert 40 not in by_candidate
    assert event_reversals.effective_event_datetime(
        {
            "event_type": "read",
            "occurred_at": "2026",
            "metadata": json.dumps({"read_source": "goodreads_csv", "time_precision": "day"}),
        }
    ) == datetime(2026, 1, 1, 0, 0, tzinfo=UTC)


def test_rated_at_preserves_2017_and_2018_inline_edits_while_unedited_imports_decay():
    rated_now = NOW.isoformat()
    events = [
        # Inline 5-star edit on a 2017-01-01 read -> retained via metadata.rated_at
        {
            "id": 1,
            "candidate_id": 101,
            "event_type": "read",
            "value": 5.0,
            "occurred_at": "2017-01-01",
            "metadata": json.dumps(
                {
                    "read_source": "goodreads_csv",
                    "time_precision": "day",
                    "rated_at": rated_now,
                }
            ),
            "title": "Edited 2017 Favorite",
            "author": "Writer A",
            "genres": ["Solar myth"],
        },
        # Inline 4-star edit on a 2018-06-01 read -> retained via metadata.rated_at
        {
            "id": 2,
            "candidate_id": 102,
            "event_type": "read",
            "value": 4.0,
            "occurred_at": "2018-06-01",
            "metadata": {
                "read_source": "goodreads_csv",
                "time_precision": "day",
                "rated_at": rated_now,
            },
            "title": "Edited 2018 Liked",
            "author": "Writer B",
            "genres": ["Solar myth"],
        },
        # Unedited 2017-01-01 5-star import -> decays by read_at (< 0.05) and drops
        {
            "id": 3,
            "candidate_id": 103,
            "event_type": "read",
            "value": 5.0,
            "occurred_at": "2017-01-01",
            "metadata": json.dumps({"read_source": "goodreads_csv", "time_precision": "day"}),
            "title": "Unedited 2017 Import",
            "author": "Writer C",
            "genres": ["Dark thriller"],
        },
        # Unedited 2018-06-01 4-star import -> decays by read_at (< 0.05) and drops
        {
            "id": 4,
            "candidate_id": 104,
            "event_type": "read",
            "value": 4.0,
            "occurred_at": "2018-06-01",
            "metadata": json.dumps({"read_source": "goodreads_csv", "time_precision": "day"}),
            "title": "Unedited 2018 Import",
            "author": "Writer D",
            "genres": ["Dark thriller"],
        },
    ]

    observations = _latest_observations(events, now=NOW)
    by_candidate = {item["candidate_id"]: item for item in observations}

    assert set(by_candidate) == {101, 102}
    assert by_candidate[101]["label"] == 1.0
    assert by_candidate[101]["weight"] >= 0.05
    assert by_candidate[102]["label"] == 1.0
    assert by_candidate[102]["weight"] == 0.85


def test_decision_evidence_replay_preserves_metadata_rated_at_parity(tmp_path, monkeypatch):
    from afterword_engine.config import settings
    from afterword_engine.database import connect, initialize, transaction
    from afterword_engine.decision_evidence import (
        build_decision_evidence,
        load_decision_evidence,
        verify_decision_evidence_replay,
    )
    from afterword_engine.learning import create_recommendation_run

    monkeypatch.setattr(settings, "db", str(tmp_path / "evidence-rated-at.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    initialize(seed_demo=False)

    rated_now = NOW.isoformat()
    raw_events = split_preference_events(count=5) + [
        {
            "id": 900,
            "candidate_id": 900,
            "event_type": "read",
            "value": 5.0,
            "occurred_at": "2017-01-01",
            "metadata": json.dumps(
                {
                    "time_precision": "day",
                    "rated_at": rated_now,
                    "session_id": "private-event-metadata",
                }
            ),
            "title": "Old Read Newly Rated",
            "author": "Solar Author",
            "genres": ["Solar myth"],
        },
        {
            "id": 901,
            "candidate_id": 901,
            "event_type": "save",
            "value": None,
            "occurred_at": "2026-09-24T14:00:00Z",
            "title": "Same Day Dislike",
            "author": "Thriller Author",
            "genres": ["Dark thriller"],
        },
        {
            "id": 902,
            "candidate_id": 901,
            "event_type": "read",
            "value": 1.0,
            "occurred_at": "2026-09-24",
            "metadata": {"time_precision": "day", "rated_at": rated_now},
            "title": "Same Day Dislike",
            "author": "Thriller Author",
            "genres": ["Dark thriller"],
        },
    ]
    pre_candidates = [
        candidate(1, "Dark thriller", 50.0),
        candidate(2, "Solar myth", 49.5),
    ]
    ranked, diagnostics = personalize_recommendations(
        [dict(item) for item in pre_candidates], raw_events, now=NOW
    )
    assert diagnostics["applied"] is True
    assert [item["id"] for item in ranked] == [2, 1]

    with transaction() as con:
        source_id = con.execute("SELECT id FROM sources LIMIT 1").fetchone()[0]
        for item in pre_candidates:
            con.execute(
                "INSERT INTO candidates(id,title,author,score,status,source_id,normalized_key) "
                "VALUES(?,?,?,?,'recommended',?,?)",
                (
                    item["id"],
                    item["title"],
                    item["author"],
                    item["score"],
                    source_id,
                    f"ev-cand-{item['id']}",
                ),
            )
        evidence = build_decision_evidence(
            con,
            base_pool=pre_candidates,
            personalized_pool=ranked,
            final_pool=ranked,
            interaction_events=raw_events,
            cached_vectors={},
            ranking_metadata={
                "mode": "confidence_gated_live",
                "scope": "installation",
                **diagnostics,
            },
            discovery_slate_metadata={
                "policy_version": "discovery-slate-v1",
                "applied": False,
                "reason": "disabled",
            },
            request_context={
                "status": "recommended",
                "limit": 24,
                "offset": 0,
                "ranking_at": rated_now,
                "exploration_enabled": False,
                "exploration_epsilon": 0.0,
                "exploration_stable_top_k": 8,
            },
        )
    assert "private-event-metadata" not in json.dumps(
        {key: val for key, val in evidence.items() if not key.startswith("_")}
    )

    run_id = create_recommendation_run(ranked, decision_evidence=evidence)
    with connect() as con:
        loaded = load_decision_evidence(con, run_id)
    assert loaded is not None
    replay = verify_decision_evidence_replay(loaded)

    assert replay["personalized_ids_match"] is True
    assert replay["personalized_scores_match"] is True
    assert replay["final_ids_match"] is True
    assert replay["final_scores_match"] is True
    assert replay["max_score_drift"] == 0.0


def test_load_interaction_events_excludes_undone_feedback_and_supports_sourceless_fixture():
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    # Match engine/scripts/audit_production_pipeline.py's in-memory schema (no source column on recommendation_events).
    con.executescript(
        """
        CREATE TABLE candidates (
            id INTEGER PRIMARY KEY, title TEXT NOT NULL, author TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '', release_date TEXT, genres TEXT NOT NULL DEFAULT '[]'
        );
        CREATE TABLE feedback (
            id INTEGER PRIMARY KEY, candidate_id INTEGER NOT NULL, action TEXT NOT NULL,
            created_at TEXT, previous_status TEXT, undone_at TEXT
        );
        CREATE TABLE recommendation_events (
            id INTEGER PRIMARY KEY, event_key TEXT, candidate_id INTEGER NOT NULL,
            event_type TEXT NOT NULL, value REAL, occurred_at TEXT, metadata TEXT
        );
        """
    )
    for cid in range(1, 6):
        con.execute(
            "INSERT INTO candidates(id,title,author,genres) VALUES(?,?,?,?)",
            (cid, f"Fixture Book {cid}", f"Fixture Author {cid}", json.dumps(["Solar myth"])),
        )
    con.executemany(
        "INSERT INTO feedback(id,candidate_id,action,created_at,previous_status,undone_at) VALUES(?,?,?,?,?,?)",
        [
            (1, 1, "save", "2026-09-20T10:00:00+00:00", "recommended", None),
            (2, 2, "reject", "2026-09-21T10:00:00+00:00", "saved", "2026-09-21T10:05:00+00:00"),
            (3, 3, "save", "2026-09-22T10:00:00+00:00", "recommended", None),
            (4, 4, "reject", "2026-09-23T10:00:00+00:00", "recommended", "2026-09-23T10:05:00+00:00"),
            (5, 5, "save", "2026-09-24T10:00:00+00:00", "recommended", ""),
        ],
    )
    con.executemany(
        "INSERT INTO recommendation_events(id,event_key,candidate_id,event_type,value,occurred_at,metadata) "
        "VALUES(?,?,?,?,?,?,?)",
        [
            (10, "feedback:1", 1, "save", None, "2026-09-20T10:00:00+00:00", None),
            (11, "feedback:2", 2, "reject", None, "2026-09-21T10:00:00+00:00", None),
            (12, "undo-feedback:2", 2, "save", None, "2026-09-21T10:05:00+00:00", None),
        ],
    )

    loaded = ip.load_interaction_events(con)
    con.close()

    by_candidate = {item["candidate_id"]: item for item in loaded}
    assert set(by_candidate) == {1, 2, 3, 5}
    assert by_candidate[1]["event_key"] == "feedback:1"
    assert by_candidate[2]["event_key"] == "undo-feedback:2"
    assert by_candidate[2]["event_type"] == "save"
    assert by_candidate[3]["event_key"] is None
    assert by_candidate[5]["event_key"] is None


def test_latest_observations_undo_compensations_preserve_read_ratings_and_two_year_decay():
    events = [
        # 1-star read followed by an accidental shortlist + undo (and negative-id snapshot undo)
        {
            **interaction(1, "read", "Dark thriller", value=1, days_ago=10),
            "event_key": "read:00000001",
        },
        {
            **interaction(2, "save", "Dark thriller", days_ago=0),
            "title": "Interaction book 1",
            "author": "Writer 1",
            "event_key": "undo-feedback:20",
        },
        {
            **interaction(-3, "restore", "Dark thriller", days_ago=0),
            "title": "Interaction book 1",
            "author": "Writer 1",
        },
        # 5-star read followed by pass + undo
        {
            **interaction(4, "read", "Solar myth", value=5, days_ago=730),
            "event_key": "read:00000002",
        },
        {
            **interaction(5, "restore", "Solar myth", days_ago=0),
            "title": "Interaction book 4",
            "author": "Writer 4",
            "source": "ui_undo",
        },
        # 730-day-old Librarr acquisition followed by pass + undo back to imported
        {
            **interaction(6, "librarr_import", "Solar myth", days_ago=730),
            "event_key": "librarr-import:6",
        },
        {
            **interaction(7, "librarr_import", "Solar myth", days_ago=0),
            "title": "Interaction book 6",
            "author": "Writer 6",
            "event_key": "undo-feedback:21",
        },
        # 730-day-old save followed by restore + undo back to saved
        {
            **interaction(8, "save", "Solar myth", days_ago=730),
            "event_key": "feedback:8",
        },
        {
            **interaction(9, "save", "Solar myth", days_ago=0),
            "title": "Interaction book 8",
            "author": "Writer 8",
            "event_key": "undo-feedback:22",
        },
    ]

    observations = {
        item["candidate_id"]: item for item in _latest_observations(events, now=NOW)
    }
    assert set(observations) == {1, 4, 6, 8}
    assert observations[1]["label"] == 0.0
    assert observations[1]["reliability"] == 1.0
    assert observations[4]["label"] == 1.0
    assert abs(observations[4]["weight"] - 0.5) < 1e-9
    assert observations[6]["label"] == 1.0
    assert observations[6]["reliability"] == 0.70
    assert abs(observations[6]["weight"] - 0.35) < 1e-9
    assert observations[8]["label"] == 1.0
    assert abs(observations[8]["weight"] - 0.5) < 1e-9

    # Also confirm personalize_recommendations keeps 1-star and 5-star signals intact after undo compensations.
    read_events = []
    for i in range(1, 7):
        read_events.append(interaction(i, "read", "Solar myth", value=5, days_ago=30))
        read_events.append(
            {
                **interaction(100 + i, "restore", "Solar myth", days_ago=0),
                "title": f"Interaction book {i}",
                "author": f"Writer {i}",
                "event_key": f"undo-feedback:{100 + i}",
            }
        )
        read_events.append(interaction(6 + i, "read", "Dark thriller", value=1, days_ago=30))
        read_events.append(
            {
                **interaction(200 + i, "save", "Dark thriller", days_ago=0),
                "title": f"Interaction book {6 + i}",
                "author": f"Writer {6 + i}",
                "event_key": f"undo-feedback:{200 + i}",
            }
        )
    ranked, diagnostics = personalize_recommendations(
        [candidate(501, "Dark thriller", 50), candidate(502, "Solar myth", 50)],
        read_events,
        now=NOW,
    )
    assert diagnostics["applied"] is True
    assert [item["id"] for item in ranked] == [502, 501]
    assert ranked[0]["score"] > 50 > ranked[1]["score"]


def test_legacy_saved_and_imported_candidates_without_prior_events_expose_undo_fallback():
    events = [
        {
            **interaction(1, "save", "Solar myth", days_ago=2),
            "event_key": "undo-feedback:30",
        },
        {
            **interaction(2, "librarr_import", "Solar myth", days_ago=1),
            "event_key": "undo-feedback:31",
        },
        # Multiple fallback compensations for the same legacy book still resolve to the latest fallback.
        {
            **interaction(3, "save", "Dark thriller", days_ago=5),
            "event_key": "undo-feedback:32",
        },
        {
            **interaction(4, "reject", "Dark thriller", days_ago=1),
            "title": "Interaction book 3",
            "author": "Writer 3",
            "event_key": "undo-feedback:33",
        },
    ]

    observations = {
        item["candidate_id"]: item for item in _latest_observations(events, now=NOW)
    }
    assert set(observations) == {1, 2, 4}
    assert observations[1]["label"] == 1.0
    assert observations[1]["reliability"] == 1.0
    assert observations[2]["label"] == 1.0
    assert observations[2]["reliability"] == 0.70
    assert observations[4]["label"] == 0.0
    assert observations[4]["reliability"] == 1.0


def test_lending_flags_and_bisac_umbrellas_never_occupy_subject_slots_or_explanations():
    noisy_item = {
        "id": 901,
        "title": "Archive Edition",
        "author": "Ada Author",
        "genres": [
            "In library",
            "Accessible book",
            "Protected DAISY",
            "Borrowable",
            "Books to borrow",
            "Internet Archive",
            "Hardcover Fiction",
            "FICTION / Science Fiction / Space Opera",
            "Young Adult Fiction",
            "Biography",
            "First contact",
            "Time travel",
        ],
    }
    features = ip._book_features(noisy_item)
    subject_features = {value for value in features if value.startswith("subject:")}
    assert subject_features == {
        "subject:science fiction",
        "subject:space opera",
        "subject:biography",
        "subject:first contact",
    }

    events = []
    for index in range(10):
        events.append(
            {
                **interaction(index + 1, "save", f"Saved Author {index}"),
                "genres": [
                    "In library",
                    "Accessible book",
                    "Protected DAISY",
                    "Space opera",
                ],
            }
        )
    for index in range(10):
        events.append(
            {
                **interaction(index + 21, "reject", f"Rejected Author {index}"),
                "genres": [
                    "In library",
                    "Accessible book",
                    "Protected DAISY",
                    "True crime",
                ],
            }
        )

    candidates = [
        {
            **candidate(910, "Unseen", 50.0),
            "author": "Candidate One",
            "genres": [
                "In library",
                "Accessible book",
                "Protected DAISY",
                "FICTION / Science Fiction / Space Opera",
            ],
        },
        {
            **candidate(911, "Unseen", 50.0),
            "author": "Candidate Two",
            "genres": [
                "In library",
                "Accessible book",
                "Protected DAISY",
                "NONFICTION / True Crime / General",
            ],
        },
        {
            **candidate(912, "Unseen", 50.0),
            "author": "Candidate Three",
            "genres": [
                "In library",
                "Accessible book",
                "Protected DAISY",
                "Hardcover Fiction",
            ],
        },
    ]

    ranked, diagnostics = personalize_recommendations(candidates, events, now=NOW)
    by_id = {item["id"]: item for item in ranked}

    assert diagnostics["applied"] is True
    assert by_id[910]["score"] > 50.0
    assert by_id[911]["score"] < 50.0
    assert by_id[912]["score"] == 50.0
    assert any("(subject Space Opera)" in line for line in by_id[910]["explanation"])
    assert any("(subject True Crime)" in line for line in by_id[911]["explanation"])
    for item in ranked:
        joined = " ".join(item.get("explanation") or []).casefold()
        for forbidden in (
            "in library",
            "accessible book",
            "protected daisy",
            "hardcover fiction",
            "subject fiction",
            "subject nonfiction",
        ):
            assert forbidden not in joined


def test_six_rejected_collaborations_qualify_writer_cap_multi_author_delta_and_spare_one_off_collaborators():
    events = []
    # Six rejected collaborations by Writer Alpha with six distinct one-off collaborators.
    for index in range(1, 7):
        events.append(
            {
                "id": index,
                "candidate_id": index,
                "event_type": "reject",
                "value": None,
                "occurred_at": NOW.isoformat(),
                "title": f"Alpha Collab {index}",
                "author": f"Writer Alpha (Goodreads Author) & OneOff Partner {index}",
                "genres": ["Neutral topic"],
            }
        )
    # Six rejected collaborations by Writer Beta with six distinct one-off collaborators.
    for index in range(1, 7):
        cid = 20 + index
        events.append(
            {
                "id": cid,
                "candidate_id": cid,
                "event_type": "reject",
                "value": None,
                "occurred_at": NOW.isoformat(),
                "title": f"Beta Collab {index}",
                "author": f"Writer Beta, Jr. with Beta Partner {index}",
                "genres": ["Neutral topic"],
            }
        )
    # Twelve saved books by distinct authors so complement and mature/Wilson gates pass cleanly.
    for index in range(1, 13):
        cid = 50 + index
        events.append(
            {
                "id": cid,
                "candidate_id": cid,
                "event_type": "save",
                "value": None,
                "occurred_at": NOW.isoformat(),
                "title": f"Saved Favorite {index}",
                "author": f"Saved Writer {index}",
                "genres": ["Other topic"],
            }
        )
    # Six saved collaborations by Writer Gamma to verify positive clean contributor naming & section order.
    for index in range(1, 7):
        cid = 80 + index
        events.append(
            {
                "id": cid,
                "candidate_id": cid,
                "event_type": "save",
                "value": None,
                "occurred_at": NOW.isoformat(),
                "title": f"Gamma Collab {index}",
                "author": f"Writer Gamma (Author) and Gamma Partner {index}",
                "genres": ["Neutral topic"],
            }
        )

    candidates = [
        {
            "id": 901,
            "title": "Alpha Solo",
            "author": "Writer Alpha",
            "genres": ["Unseen subject"],
            "score": 60.0,
            "status": "recommended",
            "metadata_confidence": 1.0,
            "explanation": ["Closest highly rated title: Anchor", "From Sci-Fi Feed"],
        },
        {
            "id": 902,
            "title": "Alpha & Beta Mega Collaboration",
            "author": "Writer Alpha (Goodreads Author) & Writer Beta",
            "genres": ["Unseen subject"],
            "score": 60.0,
            "status": "recommended",
            "metadata_confidence": 1.0,
            "explanation": [],
        },
        {
            "id": 903,
            "title": "One-Off Partner Solo",
            "author": "OneOff Partner 1",
            "genres": ["Unseen subject"],
            "score": 60.0,
            "status": "recommended",
            "metadata_confidence": 1.0,
            "explanation": [],
        },
        {
            "id": 904,
            "title": "Gamma & Unrelated Coauthor",
            "author": "Unrelated Coauthor & Writer Gamma (Goodreads Author)",
            "genres": ["Unseen subject"],
            "score": 60.0,
            "status": "recommended",
            "metadata_confidence": 1.0,
            "explanation": [
                "Closest highly rated title: Anchor",
                "From Sci-Fi Feed",
                "Reduced: catalog details are sparse",
            ],
        },
    ]

    ranked, diagnostics = personalize_recommendations(candidates, events, now=NOW)
    by_id = {item["id"]: item for item in ranked}

    assert diagnostics["applied"] is True
    # Writer Alpha solo is penalized.
    assert by_id[901]["score"] < 60.0
    assert 60.0 - by_id[901]["score"] <= ip.MAX_AUTHOR_ADJUSTMENT
    # Combined Alpha + Beta author penalty never exceeds MAX_AUTHOR_ADJUSTMENT = 4.0.
    assert by_id[902]["score"] >= 60.0 - ip.MAX_AUTHOR_ADJUSTMENT
    assert 60.0 - by_id[902]["score"] <= ip.MAX_AUTHOR_ADJUSTMENT
    assert by_id[902]["explanation"] == [
        "Lowered using books you rejected or rated poorly (author Writer Alpha)"
    ] or by_id[902]["explanation"] == [
        "Lowered using books you rejected or rated poorly (author Writer Beta)"
    ]
    assert "Goodreads Author" not in " ".join(by_id[902]["explanation"])

    # One-off collaborator is completely spared.
    assert by_id[903]["score"] == 60.0
    assert by_id[903]["explanation"] == []

    # Positive co-author adjustment names only clean contributor "Writer Gamma" and preserves section order.
    assert by_id[904]["score"] > 60.0
    assert by_id[904]["explanation"] == [
        "Closest highly rated title: Anchor",
        "Raised using books you shortlisted, added to Librarr, or rated highly (author Writer Gamma)",
        "From Sci-Fi Feed",
        "Reduced: catalog details are sparse",
    ]


def test_placeholder_authors_never_qualify_as_shared_live_author_feature():
    events = [
        {
            "id": idx,
            "candidate_id": idx,
            "event_type": "reject",
            "value": None,
            "occurred_at": NOW.isoformat(),
            "title": f"Unknown Anthology {idx}",
            "author": "Unknown author" if idx <= 6 else "Various",
            "genres": [f"Unique reject genre {idx}"],
        }
        for idx in range(1, 13)
    ] + [
        {
            "id": 20 + idx,
            "candidate_id": 20 + idx,
            "event_type": "save",
            "value": None,
            "occurred_at": NOW.isoformat(),
            "title": f"Saved Known {idx}",
            "author": f"Distinct Writer {idx}",
            "genres": [f"Unique save genre {idx}"],
        }
        for idx in range(1, 7)
    ]
    candidates = [
        {
            "id": 501,
            "title": "New Unknown Candidate",
            "author": "Unknown author",
            "genres": ["Fresh genre"],
            "score": 55.0,
            "status": "recommended",
            "metadata_confidence": 1.0,
            "explanation": [],
        },
        {
            "id": 502,
            "title": "New Various Candidate",
            "author": "Various",
            "genres": ["Fresh genre"],
            "score": 55.0,
            "status": "recommended",
            "metadata_confidence": 1.0,
            "explanation": [],
        },
    ]

    ranked, diagnostics = personalize_recommendations(candidates, events, now=NOW)
    assert diagnostics["applied"] is False
    assert [item["score"] for item in ranked] == [55.0, 55.0]


def test_feature_key_deletes_mn_combining_marks_without_splitting_tokens():
    import unicodedata

    for form in ("NFC", "NFD"):
        assert ip._feature_key(unicodedata.normalize(form, "Littérature")) == "litterature"
        assert ip._feature_key(unicodedata.normalize(form, "Bande dessinée")) == "bande dessinee"
        assert ip._feature_key(unicodedata.normalize(form, "Épopée nordique")) == "epopee nordique"
        assert ip._feature_key(unicodedata.normalize(form, "Łódź noir")) == "lodz noir"

    events = [
        {
            "id": idx,
            "candidate_id": idx,
            "event_type": "save",
            "value": None,
            "occurred_at": NOW.isoformat(),
            "title": f"Saved BD {idx}",
            "author": f"Artist {idx}",
            "genres": ["Bande dessinée" if idx % 2 else "Bande dessinee"],
        }
        for idx in range(1, 7)
    ] + [
        {
            "id": 20 + idx,
            "candidate_id": 20 + idx,
            "event_type": "reject",
            "value": None,
            "occurred_at": NOW.isoformat(),
            "title": f"Rejected Other {idx}",
            "author": f"Writer {idx}",
            "genres": ["Corporate thriller"],
        }
        for idx in range(1, 7)
    ]
    candidates = [
        {
            "id": 701,
            "title": "New Accented Graphic Novel",
            "author": "Fresh Creator",
            "genres": ["Bande dessinée"],
            "score": 50.0,
            "status": "recommended",
            "metadata_confidence": 1.0,
            "explanation": [],
        }
    ]

    ranked, diag = personalize_recommendations(candidates, events, now=NOW)
    assert diag["applied"] is True
    assert ranked[0]["score"] > 50.0
    assert any("subject Bande dessinée" in line for line in ranked[0]["explanation"])


def test_latest_observations_clears_piranesi_subtitle_rejection_and_collapses_variants(
    tmp_path, monkeypatch
):
    from afterword_engine.config import settings
    from afterword_engine.database import connect, initialize, transaction
    from afterword_engine.learning import record_event_in_connection

    monkeypatch.setattr(settings, "db", str(tmp_path / "obs-variants.db"))
    initialize()

    executed_queries: list[str] = []
    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE is_default=1 LIMIT 1"
        ).fetchone()[0]
        con.execute("DELETE FROM candidates")

        def insert_cand(title: str, author: str, genres: list[str], status: str) -> int:
            cid = con.execute(
                "INSERT INTO candidates(title,author,genres,score,status,source_id,normalized_key) "
                "VALUES(?,?,?,75.0,?,?,?)",
                (
                    title,
                    author,
                    json.dumps(genres),
                    status,
                    source_id,
                    f"obs-{title.casefold()}-{author.casefold()}",
                ),
            ).lastrowid
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',metadata_confidence=1.0 "
                "WHERE candidate_id=?",
                (cid,),
            )
            return int(cid)

        # 1) Rejecting "Piranesi: A Novel" and later restoring bare "Piranesi" clears the rejection.
        piranesi_sub = insert_cand(
            "Piranesi: A Novel", "Susanna Clarke", ["Labyrinth fantasy"], "rejected"
        )
        piranesi_bare = insert_cand(
            "Piranesi",
            "Susanna Clarke, Chiwetel Ejiofor (Narrator)",
            ["Labyrinth fantasy"],
            "recommended",
        )
        record_event_in_connection(
            con,
            event_key="ev-piranesi-reject",
            candidate_id=piranesi_sub,
            event_type="reject",
            source="ui",
            occurred_at=(NOW - timedelta(days=5)).isoformat(),
        )
        record_event_in_connection(
            con,
            event_key="ev-piranesi-restore",
            candidate_id=piranesi_bare,
            event_type="restore",
            source="ui",
            occurred_at=(NOW - timedelta(days=1)).isoformat(),
        )

        # 2) Accented + translator variant collapses with ASCII edition into 1 observation.
        solaris_pl = insert_cand(
            "Solaris", "Stanisław Lem, Bill Johnston (Translator)", ["First contact"], "rejected"
        )
        solaris_en = insert_cand(
            "Solaris: A Novel", "Stanislaw Lem", ["First contact"], "saved"
        )
        record_event_in_connection(
            con,
            event_key="ev-solaris-reject",
            candidate_id=solaris_pl,
            event_type="reject",
            source="ui",
            occurred_at=(NOW - timedelta(days=4)).isoformat(),
        )
        record_event_in_connection(
            con,
            event_key="ev-solaris-save",
            candidate_id=solaris_en,
            event_type="save",
            source="ui",
            occurred_at=(NOW - timedelta(days=2)).isoformat(),
        )

        # 3) Distinct subtitled sequels remain separate observations!
        dt_one = insert_cand(
            "The Dark Tower: The Gunslinger", "Stephen King", ["Weird western"], "saved"
        )
        dt_two = insert_cand(
            "The Dark Tower: The Drawing of the Three",
            "Stephen King",
            ["Weird western"],
            "rejected",
        )
        record_event_in_connection(
            con,
            event_key="ev-dark-tower-01",
            candidate_id=dt_one,
            event_type="save",
            source="ui",
            occurred_at=(NOW - timedelta(days=3)).isoformat(),
        )
        record_event_in_connection(
            con,
            event_key="ev-dark-tower-02",
            candidate_id=dt_two,
            event_type="reject",
            source="ui",
            occurred_at=(NOW - timedelta(days=2)).isoformat(),
        )

    with connect() as con:
        con.set_trace_callback(executed_queries.append)
        loaded_events = ip.load_interaction_events(con)
        con.set_trace_callback(None)

    assert all("candidate_quality" not in sql.casefold() for sql in executed_queries)

    observations = _latest_observations(loaded_events, now=NOW)
    obs_by_cid = {obs["candidate_id"]: obs for obs in observations}

    assert piranesi_sub not in obs_by_cid
    assert piranesi_bare not in obs_by_cid
    assert solaris_pl not in obs_by_cid
    assert obs_by_cid[solaris_en]["label"] == 1.0
    assert obs_by_cid[dt_one]["label"] == 1.0
    assert obs_by_cid[dt_two]["label"] == 0.0


def test_ceiling_and_floor_cards_with_zero_post_clamp_delta_omit_reasons_and_counts():
    events = [
        {**interaction(idx, "save", "Solar myth"), "author": "Solar Master"}
        for idx in range(1, 9)
    ] + [
        {**interaction(10 + idx, "reject", "Grimdark"), "author": "Grim Writer"}
        for idx in range(1, 9)
    ]

    vec_pos = np.array([1.0, 0.0], dtype=np.float32)
    vec_neg = np.array([0.0, 1.0], dtype=np.float32)
    interaction_vectors = {
        **{idx: vec_pos for idx in range(1, 9)},
        **{10 + idx: vec_neg for idx in range(1, 9)},
    }

    ceiling_and_floor = [
        {
            **candidate(901, "Solar myth", 100.0),
            "author": "Solar Master",
            "explanation": ["Closest highly rated title: Dune", "From Feed"],
        },
        {
            **candidate(902, "Solar myth", 99.98),
            "author": "Solar Master",
            "explanation": ["From Feed"],
        },
        {
            **candidate(903, "Grimdark", 0.0),
            "author": "Grim Writer",
            "explanation": ["From Feed"],
        },
    ]
    candidate_vectors = {901: vec_pos, 902: vec_pos, 903: vec_neg}

    ranked, diag = personalize_recommendations(
        ceiling_and_floor,
        events,
        now=NOW,
        interaction_vectors=interaction_vectors,
        candidate_vectors=candidate_vectors,
    )
    assert diag["applied"] is False
    assert diag["adjusted_candidates"] == 0
    assert diag["semantic_adjusted_candidates"] == 0
    assert diag["max_score_adjustment"] == 0.0
    by_id = {item["id"]: item for item in ranked}
    assert by_id[901]["score"] == 100.0
    assert by_id[901]["explanation"] == ["Closest highly rated title: Dune", "From Feed"]
    assert by_id[902]["score"] == 99.98
    assert by_id[902]["explanation"] == ["From Feed"]
    assert by_id[903]["score"] == 0.0
    assert by_id[903]["explanation"] == ["From Feed"]

    # Legacy pre-v4 replay flag preserves historical pre-clamp reason & count behavior.
    legacy_ranked, legacy_diag = personalize_recommendations(
        ceiling_and_floor,
        events,
        now=NOW,
        interaction_vectors=interaction_vectors,
        candidate_vectors=candidate_vectors,
        legacy_pre_clamp_delta=True,
    )
    assert legacy_diag["applied"] is True
    assert legacy_diag["adjusted_candidates"] == 3
    assert legacy_diag["semantic_adjusted_candidates"] == 3
    legacy_by_id = {item["id"]: item for item in legacy_ranked}
    assert any("Raised using" in line for line in legacy_by_id[901]["explanation"])
    assert any("Lowered using" in line for line in legacy_by_id[903]["explanation"])


def test_shared_effective_event_datetime_and_metadata_modes():
    # Strict mode (allow_legacy_fallbacks=False): does not fall back to created_at or action,
    # and does not strip padded event_type.
    missing_occurred = {
        "action": "read",
        "created_at": "2025-06-10",
    }
    assert event_reversals.effective_event_datetime(missing_occurred) is None
    assert event_reversals.effective_event_datetime(
        missing_occurred, allow_legacy_fallbacks=True
    ) == datetime(2025, 6, 10, 0, 0, tzinfo=UTC)

    # When occurred_at is present as a day-only date, allow_legacy_fallbacks=True still
    # treats it as day-precision (end of day).
    day_read_via_action = {
        "action": "  READ  ",
        "occurred_at": "2025-06-10",
    }
    assert event_reversals.effective_event_datetime(
        day_read_via_action, allow_legacy_fallbacks=True
    ) == datetime(2025, 6, 10, 23, 59, 59, 999999, tzinfo=UTC)

    # Padded event_type is NOT stripped when allow_legacy_fallbacks=False, so it does not
    # match "read" and keeps midnight instead of end-of-day.
    padded_read = {
        "event_type": " read ",
        "occurred_at": "2025-06-10",
    }
    assert event_reversals.effective_event_datetime(
        padded_read, allow_legacy_fallbacks=False
    ) == datetime(2025, 6, 10, 0, 0, tzinfo=UTC)
    assert event_reversals.effective_event_datetime(
        padded_read, allow_legacy_fallbacks=True
    ) == datetime(2025, 6, 10, 23, 59, 59, 999999, tzinfo=UTC)

    # Partial years remain start-of-year even when time_precision='day'.
    partial_year_read = {
        "event_type": "read",
        "occurred_at": "2024",
        "metadata": json.dumps({"time_precision": "day"}),
    }
    for allow_legacy in (False, True):
        assert event_reversals.effective_event_datetime(
            partial_year_read, allow_legacy_fallbacks=allow_legacy
        ) == datetime(2024, 1, 1, 0, 0, tzinfo=UTC)

    # Malformed metadata JSON returns (None, None) cleanly via ValueError catch.
    assert event_reversals.extract_read_event_metadata('{"rated_at": bad}') == (None, None)
    assert event_reversals.parse_event_datetime("  2024/05  ") == datetime(
        2024, 5, 1, 0, 0, tzinfo=UTC
    )
    assert event_reversals._parse_event_timestamp("2024") == datetime(
        2024, 1, 1, 0, 0, tzinfo=UTC
    )

