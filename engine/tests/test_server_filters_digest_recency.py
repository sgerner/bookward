import json
from pathlib import Path

import pytest
from fastapi import Response
from fastapi.testclient import TestClient

from auth_helpers import authenticated_headers
from afterword_engine import profiles
from afterword_engine.config import settings
from afterword_engine.database import initialize, normalize_key, row, rows, transaction
from afterword_engine.main import (
    api_recommendations,
    api_recommendations_page,
    app,
    recommendations,
    recommendations_page,
)
from afterword_engine.secrets import seal


@pytest.fixture()
def database(tmp_path: Path):
    settings.db = str(tmp_path / "test.db")
    initialize()
    profiles.initialize_auth()
    return settings.db


def _seed_candidate(
    con,
    *,
    title: str,
    author: str,
    score: float,
    genres: list[str],
    description: str = "A richly drawn speculative novel.",
    status: str = "recommended",
    source_id: int = 1,
) -> int:
    key = normalize_key(title, author)
    cursor = con.execute(
        """
        INSERT INTO candidates (
            source_id, normalized_key, title, author, description, cover_url,
            release_date, date_kind, genres, source_url, score, explanation, status
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            source_id,
            key,
            title,
            author,
            description,
            "https://covers.openlibrary.org/b/id/8228691-L.jpg",
            "2026-10-01",
            "day",
            json.dumps(genres),
            f"https://openlibrary.org/works/OL{abs(hash(key)) % 900000 + 100000}W",
            score,
            json.dumps(["Strong thematic alignment"]),
            status,
        ),
    )
    candidate_id = int(cursor.lastrowid)
    con.execute(
        """
        INSERT OR REPLACE INTO candidate_quality (
            candidate_id, quality_status, quality_score, metadata_confidence, audited_at
        ) VALUES (?, 'accepted', 0.95, 0.9, CURRENT_TIMESTAMP)
        """,
        (candidate_id,),
    )
    return candidate_id


def test_overview_exposes_full_pool_genres_and_server_filters_beyond_page_one(database):
    with transaction() as con:
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM candidate_quality")
        seeded_ids: list[int] = []
        for idx in range(1, 41):
            is_deep_target = idx == 35
            cid = _seed_candidate(
                con,
                title=f"Catalog Entry {idx:02d}" + (" Quasar Cipher" if is_deep_target else ""),
                author=f"Author {idx:02d}",
                score=float(100 - idx),
                genres=(
                    ["Xenolinguistics", "Archive Science"]
                    if is_deep_target
                    else ["Space Opera" if idx % 2 == 0 else "Epic Fantasy"]
                ),
                description=(
                    "Decodes an ancient quasar-cipher broadcast across deep space."
                    if is_deep_target
                    else f"Standard adventure volume {idx}."
                ),
            )
            seeded_ids.append(cid)
        deep_target_id = seeded_ids[34]

    with TestClient(app, headers=authenticated_headers()) as client:
        overview = client.get("/api/overview", params={"recommendation_limit": 24})
        assert overview.status_code == 200
        payload = overview.json()
        assert len(payload["recommendations"]) == 24
        assert payload["recommendations_has_more"] is True
        assert "Xenolinguistics" in payload["recommendation_genres"]
        assert "Archive Science" in payload["recommendation_genres"]
        assert all(item["id"] != deep_target_id for item in payload["recommendations"])

        by_search = client.get(
            "/api/recommendations",
            params={
                "status": "recommended",
                "limit": 8,
                "offset": 0,
                "search": "quasar-cipher",
            },
        )
        assert by_search.status_code == 200
        search_items = by_search.json()
        assert [item["title"] for item in search_items] == [
            "Catalog Entry 35 Quasar Cipher"
        ]

        by_genre = client.get(
            "/api/recommendations",
            params={
                "status": "recommended",
                "limit": 8,
                "offset": 0,
                "genre": "xenolinguistics",
            },
        )
        assert by_genre.status_code == 200
        assert [item["title"] for item in by_genre.json()] == [
            "Catalog Entry 35 Quasar Cipher"
        ]

        # Multi-page filtered pagination across 20 Space Opera books.
        collected_ids: list[int] = []
        offset = 0
        while True:
            page_res = client.get(
                "/api/recommendations",
                params={
                    "status": "recommended",
                    "limit": 8,
                    "offset": offset,
                    "genre": "Space Opera",
                },
            )
            assert page_res.status_code == 200
            batch = page_res.json()
            if not batch:
                break
            collected_ids.extend(item["id"] for item in batch)
            offset += len(batch)
        assert len(collected_ids) == 20
        assert len(set(collected_ids)) == 20


def test_filtered_recommendations_skip_llm_reranker_and_full_slate_evidence(
    database, monkeypatch
):
    import afterword_engine.llm_reranker as llm_reranker

    rerank_calls = 0

    def fake_rerank(reads, candidates, **kwargs):
        nonlocal rerank_calls
        rerank_calls += 1
        return list(candidates), {"applied": True, "reranked_count": len(candidates)}

    monkeypatch.setattr(llm_reranker, "rerank_with_llm_sync", fake_rerank)
    with transaction() as con:
        con.execute(
            "INSERT OR REPLACE INTO settings(key, value) VALUES ('llm_rerank_enabled', '1')"
        )
        con.execute(
            "INSERT OR REPLACE INTO settings(key, value) VALUES ('llm_rerank_api_key', ?)",
            (seal("sk-test-secret"),),
        )

    with TestClient(app, headers=authenticated_headers()) as client:
        unfiltered = client.get(
            "/api/recommendations", params={"status": "recommended", "limit": 4}
        )
        assert unfiltered.status_code == 200
        assert rerank_calls == 1

        latest_unfiltered = row(
            "SELECT e.capture_status, e.reason, e.payload_bytes "
            "FROM recommendation_run_evidence e "
            "JOIN recommendation_runs r ON r.id = e.run_id "
            "ORDER BY r.created_at DESC, r.rowid DESC LIMIT 1"
        )
        assert latest_unfiltered["capture_status"] == "complete"
        assert latest_unfiltered["payload_bytes"] > 0

        target_title = unfiltered.json()[0]["title"]
        filtered = client.get(
            "/api/recommendations",
            params={"status": "recommended", "limit": 4, "search": target_title[:8]},
        )
        assert filtered.status_code == 200
        assert len(filtered.json()) >= 1
        assert rerank_calls == 1  # External LLM reranker was NOT called for filtered query

        latest_filtered = row(
            "SELECT e.capture_status, e.reason, e.payload_bytes, e.vector_count "
            "FROM recommendation_run_evidence e "
            "JOIN recommendation_runs r ON r.id = e.run_id "
            "ORDER BY r.created_at DESC, r.rowid DESC LIMIT 1"
        )
        assert latest_filtered["capture_status"] == "incomplete"
        assert latest_filtered["reason"] == "filtered_query"
        assert latest_filtered["vector_count"] == 0
        assert latest_filtered["payload_bytes"] < latest_unfiltered["payload_bytes"]

        runs_before_empty = row("SELECT COUNT(*) count FROM recommendation_runs")["count"]
        empty_filtered = client.get(
            "/api/recommendations",
            params={"status": "recommended", "limit": 4, "search": "piranesi"},
        )
        assert empty_filtered.status_code == 200
        assert empty_filtered.json() == []
        assert "x-bookward-recommendation-run" not in empty_filtered.headers
        assert row("SELECT COUNT(*) count FROM recommendation_runs")["count"] == runs_before_empty


def test_v1_recommendations_token_and_direct_python_call_compatibility(database):
    # Direct Python call compatibility (Annotated default = None avoids FastAPI Query sentinel).
    direct_all = recommendations(Response())
    assert len(direct_all) == 4
    direct_v1 = api_recommendations(Response())
    assert len(direct_v1) == 4

    with TestClient(app, headers=authenticated_headers()) as client:
        created = client.post(
            "/api/settings/api-tokens", json={"name": "External Reader"}
        )
        assert created.status_code == 200
        token = created.json()["token"]

        unfiltered = client.get(
            "/api/v1/recommendations",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert unfiltered.status_code == 200
        assert len(unfiltered.json()) == 4

        target_title = unfiltered.json()[0]["title"]
        filtered = client.get(
            "/api/v1/recommendations",
            params={"search": target_title[:8]},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert filtered.status_code == 200
        assert any(item["title"] == target_title for item in filtered.json())


def test_digest_review_hydrates_rank_thirty_unread_picks_and_excludes_acted_books(
    database,
):
    with transaction() as con:
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM candidate_quality")
        seeded_ids: list[int] = []
        for idx in range(1, 36):
            cid = _seed_candidate(
                con,
                title=f"Digest Pool Book {idx:02d}",
                author=f"Digest Author {idx:02d}",
                score=float(100 - idx),
                genres=["Literary" if idx != 30 else "Deep Catalog"],
            )
            seeded_ids.append(cid)

        rank_one_id = seeded_ids[0]
        shortlisted_id = seeded_ids[5]
        read_id = seeded_ids[10]
        rank_thirty_id = seeded_ids[29]
        digest_ids = [rank_one_id, shortlisted_id, read_id, rank_thirty_id]

        con.execute(
            """
            INSERT INTO notification_deliveries (
                id, period_key, channel, status, recipient, candidate_ids, attempts, sent_at
            ) VALUES ('deliv-w42', '2026-W42', 'discord', 'sent', 'webhook', ?, 1, CURRENT_TIMESTAMP)
            """,
            (json.dumps(digest_ids),),
        )

    with TestClient(app, headers=authenticated_headers()) as client:
        assert (
            client.post(
                f"/api/recommendations/{shortlisted_id}/feedback",
                json={"action": "save"},
            ).status_code
            == 200
        )
        assert (
            client.post(
                f"/api/recommendations/{read_id}/read", json={"rating": 4}
            ).status_code
            == 200
        )

        overview = client.get("/api/overview", params={"recommendation_limit": 24}).json()
        overview_ids = {item["id"] for item in overview["recommendations"]}
        assert rank_thirty_id not in overview_ids

        review = client.get("/api/digest/review", params={"period": "2026-W42"})
        assert review.status_code == 200
        review_payload = review.json()
        assert review_payload["found"] is True
        assert review_payload["ids"] == digest_ids
        assert [item["id"] for item in review_payload["items"]] == [
            rank_one_id,
            rank_thirty_id,
        ]
        assert review_payload["items"][1]["title"] == "Digest Pool Book 30"


def test_decision_archive_orders_newest_active_decision_first_and_filters_by_status(
    database,
):
    with transaction() as con:
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM candidate_quality")
        high_score_id = _seed_candidate(
            con,
            title="High Score Earlier Pass",
            author="Alpha Writer",
            score=96.0,
            genres=["Epic Fantasy"],
        )
        deferred_id = _seed_candidate(
            con,
            title="Mid Score Deferred Book",
            author="Beta Writer",
            score=78.0,
            genres=["Cyberpunk"],
        )
        low_score_id = _seed_candidate(
            con,
            title="Low Score Latest Pass",
            author="Gamma Writer",
            score=41.0,
            genres=["Solarpunk"],
        )
        undone_id = _seed_candidate(
            con,
            title="Temporary Pass Undone",
            author="Delta Writer",
            score=88.0,
            genres=["Noir"],
        )

    with TestClient(app, headers=authenticated_headers()) as client:
        assert (
            client.post(
                f"/api/recommendations/{high_score_id}/feedback",
                json={"action": "reject"},
            ).status_code
            == 200
        )
        assert (
            client.post(
                f"/api/recommendations/{deferred_id}/feedback",
                json={"action": "maybe_later"},
            ).status_code
            == 200
        )
        assert (
            client.post(
                f"/api/recommendations/{low_score_id}/feedback",
                json={"action": "reject"},
            ).status_code
            == 200
        )
        temp_decision = client.post(
            f"/api/recommendations/{undone_id}/feedback",
            json={"action": "reject"},
        )
        assert temp_decision.status_code == 200
        undo_res = client.post(
            f"/api/recommendations/{undone_id}/undo",
            json={"decision_id": temp_decision.json()["decision_id"]},
        )
        assert undo_res.status_code == 200

        overview = client.get("/api/overview", params={"recommendation_limit": 24}).json()
        assert [item["id"] for item in overview["decisions"]] == [
            low_score_id,
            deferred_id,
            high_score_id,
        ]
        assert overview["decision_genres"] == [
            "Cyberpunk",
            "Epic Fantasy",
            "Solarpunk",
        ]
        assert overview["decision_genres_by_status"] == {
            "all": ["Cyberpunk", "Epic Fantasy", "Solarpunk"],
            "maybe_later": ["Cyberpunk"],
            "rejected": ["Epic Fantasy", "Solarpunk"],
        }

        all_decisions = client.get(
            "/api/recommendations", params={"status": "decisions", "limit": 10}
        ).json()
        assert [item["id"] for item in all_decisions] == [
            low_score_id,
            deferred_id,
            high_score_id,
        ]

        only_deferred = client.get(
            "/api/recommendations", params={"status": "maybe_later", "limit": 10}
        ).json()
        assert [item["id"] for item in only_deferred] == [deferred_id]

        only_rejected = client.get(
            "/api/recommendations", params={"status": "rejected", "limit": 10}
        ).json()
        assert [item["id"] for item in only_rejected] == [
            low_score_id,
            high_score_id,
        ]

        filtered_rejected = client.get(
            "/api/recommendations",
            params={"status": "rejected", "genre": "Epic Fantasy", "limit": 10},
        ).json()
        assert [item["id"] for item in filtered_rejected] == [high_score_id]

        searched_decisions = client.get(
            "/api/recommendations",
            params={"status": "decisions", "search": "gamma writer", "limit": 10},
        ).json()
        assert [item["id"] for item in searched_decisions] == [low_score_id]


def test_recommendations_page_envelope_logs_exact_impressions_and_skips_empty_runs(
    database,
):
    with transaction() as con:
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM candidate_quality")
        deferred_ids: list[int] = []
        rejected_ids: list[int] = []
        for idx in range(1, 21):
            _seed_candidate(
                con,
                title=f"Space Opera Volume {idx:02d}",
                author=f"Space Author {idx:02d}",
                score=float(100 - idx),
                genres=["Space Opera"],
            )
        for idx in range(1, 7):
            deferred_ids.append(
                _seed_candidate(
                    con,
                    title=f"Deferred Xenolinguistics {idx:02d}",
                    author=f"Deferred Author {idx:02d}",
                    score=float(80 - idx),
                    genres=["Xenolinguistics"],
                )
            )
        for idx in range(1, 25):
            rejected_ids.append(
                _seed_candidate(
                    con,
                    title=f"Passed Noir {idx:02d}",
                    author=f"Noir Author {idx:02d}",
                    score=float(70 - idx),
                    genres=["Noir"],
                )
            )

    direct_page = recommendations_page(Response(), status="recommended", limit=8, offset=0)
    assert len(direct_page["items"]) == 8
    assert direct_page["has_more"] is True
    assert direct_page["recommendation_run_id"] != ""
    direct_v1_page = api_recommendations_page(Response(), status="recommended", limit=8, offset=0)
    assert len(direct_v1_page["items"]) == 8
    assert direct_v1_page["has_more"] is True

    with TestClient(app, headers=authenticated_headers()) as client:
        for cid in deferred_ids:
            assert (
                client.post(
                    f"/api/recommendations/{cid}/feedback",
                    json={"action": "maybe_later"},
                ).status_code
                == 200
            )
        for cid in rejected_ids:
            assert (
                client.post(
                    f"/api/recommendations/{cid}/feedback",
                    json={"action": "reject"},
                ).status_code
                == 200
            )

        overview = client.get(
            "/api/overview", params={"recommendation_limit": 24, "decision_limit": 24}
        ).json()
        # Overview stays bounded to 24 combined decisions (all 24 newest are rejected),
        # while exposing status-scoped genres across the entire decision archive.
        assert len(overview["decisions"]) == 24
        assert all(item["status"] == "rejected" for item in overview["decisions"])
        assert overview["decisions_has_more"] is True
        assert overview["decision_genres_by_status"] == {
            "all": ["Noir", "Xenolinguistics"],
            "maybe_later": ["Xenolinguistics"],
            "rejected": ["Noir"],
        }

        deferred_page = client.get(
            "/api/recommendations/page",
            params={"status": "maybe_later", "limit": 24, "offset": 0},
        )
        assert deferred_page.status_code == 200
        deferred_payload = deferred_page.json()
        assert len(deferred_payload["items"]) == 6
        assert all(item["status"] == "maybe_later" for item in deferred_payload["items"])
        assert deferred_payload["has_more"] is False
        assert deferred_payload["recommendation_run_id"] == ""

        runs_before = row("SELECT COUNT(*) count FROM recommendation_runs")["count"]
        impressions_before = row("SELECT COUNT(*) count FROM recommendation_impressions")["count"]

        page_one = client.get(
            "/api/recommendations/page",
            params={
                "status": "recommended",
                "limit": 8,
                "offset": 0,
                "genre": "Space Opera",
            },
        )
        assert page_one.status_code == 200
        page_one_payload = page_one.json()
        run_one = page_one_payload["recommendation_run_id"]
        assert run_one != ""
        assert page_one.headers.get("x-bookward-recommendation-run") == run_one
        assert page_one.headers.get("x-bookward-has-more") == "true"
        assert len(page_one_payload["items"]) == 8
        assert page_one_payload["has_more"] is True
        assert all(item["recommendation_run_id"] == run_one for item in page_one_payload["items"])
        page_one_ids = [int(item["id"]) for item in page_one_payload["items"]]
        assert (
            row(
                "SELECT candidate_count FROM recommendation_runs WHERE id=?",
                (run_one,),
            )["candidate_count"]
            == 8
        )
        assert [
            (int(r["candidate_id"]), int(r["rank"]))
            for r in rows(
                "SELECT candidate_id, rank FROM recommendation_impressions "
                "WHERE run_id=? ORDER BY rank",
                (run_one,),
            )
        ] == [(cid, idx) for idx, cid in enumerate(page_one_ids, 1)]
        assert [
            (int(r["candidate_id"]), int(r["rank"]))
            for r in rows(
                "SELECT candidate_id, rank FROM recommendation_evidence_exposures "
                "WHERE run_id=? ORDER BY rank",
                (run_one,),
            )
        ] == [(cid, idx) for idx, cid in enumerate(page_one_ids, 1)]
        assert row("SELECT COUNT(*) count FROM recommendation_runs")["count"] == runs_before + 1
        assert (
            row("SELECT COUNT(*) count FROM recommendation_impressions")["count"]
            == impressions_before + 8
        )

        page_two_res = client.get(
            "/api/recommendations/page",
            params={
                "status": "recommended",
                "limit": 8,
                "offset": 8,
                "genre": "Space Opera",
            },
        )
        assert page_two_res.status_code == 200
        assert page_two_res.headers.get("x-bookward-has-more") == "true"
        page_two = page_two_res.json()
        run_two = page_two["recommendation_run_id"]
        assert run_two != ""
        assert page_two_res.headers.get("x-bookward-recommendation-run") == run_two
        assert len(page_two["items"]) == 8
        assert page_two["has_more"] is True
        assert all(item["recommendation_run_id"] == run_two for item in page_two["items"])
        page_two_ids = [int(item["id"]) for item in page_two["items"]]
        assert json.loads(
            row("SELECT metadata FROM recommendation_runs WHERE id=?", (run_two,))["metadata"]
        )["offset"] == 8
        assert [
            (int(r["candidate_id"]), int(r["rank"]))
            for r in rows(
                "SELECT candidate_id, rank FROM recommendation_impressions "
                "WHERE run_id=? ORDER BY rank",
                (run_two,),
            )
        ] == [(cid, idx) for idx, cid in enumerate(page_two_ids, 9)]
        assert [
            (int(r["candidate_id"]), int(r["rank"]))
            for r in rows(
                "SELECT candidate_id, rank FROM recommendation_evidence_exposures "
                "WHERE run_id=? ORDER BY rank",
                (run_two,),
            )
        ] == [(cid, idx) for idx, cid in enumerate(page_two_ids, 9)]

        page_three_res = client.get(
            "/api/recommendations/page",
            params={
                "status": "recommended",
                "limit": 8,
                "offset": 16,
                "genre": "Space Opera",
            },
        )
        assert page_three_res.status_code == 200
        assert page_three_res.headers.get("x-bookward-has-more") == "false"
        page_three = page_three_res.json()
        run_three = page_three["recommendation_run_id"]
        assert len(page_three["items"]) == 4
        assert page_three["has_more"] is False
        page_three_ids = [int(item["id"]) for item in page_three["items"]]
        assert [
            (int(r["candidate_id"]), int(r["rank"]))
            for r in rows(
                "SELECT candidate_id, rank FROM recommendation_impressions "
                "WHERE run_id=? ORDER BY rank",
                (run_three,),
            )
        ] == [(cid, idx) for idx, cid in enumerate(page_three_ids, 17)]
        assert [
            (int(r["candidate_id"]), int(r["rank"]))
            for r in rows(
                "SELECT candidate_id, rank FROM recommendation_evidence_exposures "
                "WHERE run_id=? ORDER BY rank",
                (run_three,),
            )
        ] == [(cid, idx) for idx, cid in enumerate(page_three_ids, 17)]

        runs_after_three = row("SELECT COUNT(*) count FROM recommendation_runs")["count"]
        impressions_after_three = row("SELECT COUNT(*) count FROM recommendation_impressions")["count"]

        exhausted = client.get(
            "/api/recommendations/page",
            params={
                "status": "recommended",
                "limit": 8,
                "offset": 24,
                "genre": "Space Opera",
            },
        )
        assert exhausted.status_code == 200
        assert exhausted.json() == {
            "items": [],
            "has_more": False,
            "recommendation_run_id": "",
        }
        assert exhausted.headers.get("x-bookward-has-more") == "false"
        assert "x-bookward-recommendation-run" not in exhausted.headers

        zero_match = client.get(
            "/api/recommendations/page",
            params={
                "status": "recommended",
                "limit": 8,
                "offset": 0,
                "search": "unmatched-quasar-token",
            },
        )
        assert zero_match.status_code == 200
        assert zero_match.json() == {
            "items": [],
            "has_more": False,
            "recommendation_run_id": "",
        }
        assert zero_match.headers.get("x-bookward-has-more") == "false"
        assert "x-bookward-recommendation-run" not in zero_match.headers
        assert row("SELECT COUNT(*) count FROM recommendation_runs")["count"] == runs_after_three
        assert (
            row("SELECT COUNT(*) count FROM recommendation_impressions")["count"]
            == impressions_after_three
        )

        # Flat list contracts and exact-size headers work together on /api/recommendations and /api/v1/recommendations.
        flat_res = client.get(
            "/api/recommendations",
            params={"status": "recommended", "limit": 8, "offset": 8, "genre": "Space Opera"},
        )
        assert flat_res.status_code == 200
        assert isinstance(flat_res.json(), list)
        assert len(flat_res.json()) == 8
        assert flat_res.headers.get("x-bookward-has-more") == "true"
        flat_run = flat_res.headers["x-bookward-recommendation-run"]
        flat_ids = [int(item["id"]) for item in flat_res.json()]
        assert [
            (int(r["candidate_id"]), int(r["rank"]))
            for r in rows(
                "SELECT candidate_id, rank FROM recommendation_impressions "
                "WHERE run_id=? ORDER BY rank",
                (flat_run,),
            )
        ] == [(cid, idx) for idx, cid in enumerate(flat_ids, 9)]
        assert [
            (int(r["candidate_id"]), int(r["rank"]))
            for r in rows(
                "SELECT candidate_id, rank FROM recommendation_evidence_exposures "
                "WHERE run_id=? ORDER BY rank",
                (flat_run,),
            )
        ] == [(cid, idx) for idx, cid in enumerate(flat_ids, 9)]

        token = client.post(
            "/api/settings/api-tokens", json={"name": "Pagination Reader"}
        ).json()["token"]
        v1_flat = client.get(
            "/api/v1/recommendations",
            params={"status": "recommended", "limit": 8, "offset": 8, "genre": "Space Opera"},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert v1_flat.status_code == 200
        assert isinstance(v1_flat.json(), list)
        assert v1_flat.headers.get("x-bookward-has-more") == "true"
        assert v1_flat.headers.get("x-bookward-recommendation-run") != ""
        v1_page = client.get(
            "/api/v1/recommendations/page",
            params={"status": "recommended", "limit": 8},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert v1_page.status_code == 200
        assert v1_page.headers.get("x-bookward-has-more") == "true"
        assert len(v1_page.json()["items"]) == 8
        assert v1_page.json()["has_more"] is True


def test_mixed_status_pages_restrict_run_ids_and_offset_ranks_to_discover_items(database):
    from afterword_engine.learning import create_recommendation_run

    recommended_ids: list[int] = []
    saved_ids: list[int] = []
    imported_ids: list[int] = []
    with transaction() as con:
        con.execute("DELETE FROM candidates")
        for idx in range(1, 12):
            recommended_ids.append(
                _seed_candidate(
                    con,
                    title=f"Discover Orbit {idx:02d}",
                    author=f"Orbit Author {idx:02d}",
                    score=float(100 - idx),
                    status="recommended",
                    genres=["Space Opera"],
                )
            )
        for idx in range(1, 4):
            saved_ids.append(
                _seed_candidate(
                    con,
                    title=f"Shortlisted Nebula {idx:02d}",
                    author=f"Nebula Author {idx:02d}",
                    score=float(99 - idx),
                    status="saved",
                    genres=["Space Opera"],
                )
            )
        for idx in range(1, 3):
            imported_ids.append(
                _seed_candidate(
                    con,
                    title=f"Waitlisted Quasar {idx:02d}",
                    author=f"Quasar Author {idx:02d}",
                    score=float(96 - idx),
                    status="imported",
                    genres=["Space Opera"],
                )
            )

    with pytest.raises(ValueError, match="discovery slates"):
        create_recommendation_run([{"id": recommended_ids[0], "score": 99}], status="saved")
    with pytest.raises(ValueError, match="shortlist, imported, or archived"):
        create_recommendation_run(
            [{"id": saved_ids[0], "score": 98, "status": "saved"}],
            status="all",
        )
    with pytest.raises(ValueError, match="non-negative integer"):
        create_recommendation_run(
            [{"id": recommended_ids[0], "score": 99, "status": "recommended"}],
            offset=-1,
        )

    with TestClient(app, headers=authenticated_headers()) as client:
        token = client.post(
            "/api/settings/api-tokens", json={"name": "Mixed Status Reader"}
        ).json()["token"]
        v1_headers = {"Authorization": f"Bearer {token}"}

        # Page 1 (offset=0, limit=8, status=all): 8 Discover items at ranks 1..8
        first_res = client.get(
            "/api/recommendations/page",
            params={"status": "all", "limit": 8, "offset": 0},
        )
        assert first_res.status_code == 200
        assert first_res.headers.get("x-bookward-has-more") == "true"
        first_body = first_res.json()
        first_run = first_body["recommendation_run_id"]
        assert first_run != ""
        assert first_res.headers.get("x-bookward-recommendation-run") == first_run
        assert first_body["has_more"] is True
        assert [item["status"] for item in first_body["items"]] == ["recommended"] * 8
        assert all(item["recommendation_run_id"] == first_run for item in first_body["items"])
        first_ids = [int(item["id"]) for item in first_body["items"]]
        assert [
            (int(r["candidate_id"]), int(r["rank"]))
            for r in rows(
                "SELECT candidate_id, rank FROM recommendation_impressions "
                "WHERE run_id=? ORDER BY rank",
                (first_run,),
            )
        ] == [(cid, rank) for rank, cid in enumerate(first_ids, 1)]
        assert [
            (int(r["candidate_id"]), int(r["rank"]))
            for r in rows(
                "SELECT candidate_id, rank FROM recommendation_evidence_exposures "
                "WHERE run_id=? ORDER BY rank",
                (first_run,),
            )
        ] == [(cid, rank) for rank, cid in enumerate(first_ids, 1)]

        # Page 2 (offset=8, limit=8, status=all): 3 remaining Discover items + 3 saved + 2 imported
        mixed_res = client.get(
            "/api/recommendations/page",
            params={"status": "all", "limit": 8, "offset": 8},
        )
        assert mixed_res.status_code == 200
        assert mixed_res.headers.get("x-bookward-has-more") == "false"
        mixed_body = mixed_res.json()
        mixed_run = mixed_body["recommendation_run_id"]
        assert mixed_run != ""
        assert mixed_res.headers.get("x-bookward-recommendation-run") == mixed_run
        assert mixed_body["has_more"] is False
        assert len(mixed_body["items"]) == 8

        mixed_discover = [
            item for item in mixed_body["items"] if item["status"] == "recommended"
        ]
        mixed_non_discover = [
            item for item in mixed_body["items"] if item["status"] != "recommended"
        ]
        assert len(mixed_discover) == 3
        assert [item["status"] for item in mixed_non_discover] == [
            "saved",
            "saved",
            "saved",
            "imported",
            "imported",
        ]
        assert all(item["recommendation_run_id"] == mixed_run for item in mixed_discover)
        assert all(item["recommendation_run_id"] == "" for item in mixed_non_discover)

        mixed_discover_ids = [int(item["id"]) for item in mixed_discover]
        run_row = row(
            "SELECT candidate_count, metadata FROM recommendation_runs WHERE id=?",
            (mixed_run,),
        )
        run_meta = json.loads(run_row["metadata"])
        assert int(run_row["candidate_count"]) == 3
        assert run_meta["status"] == "recommended"
        assert run_meta["request_status"] == "all"
        assert run_meta["offset"] == 8
        assert [
            (int(r["candidate_id"]), int(r["rank"]))
            for r in rows(
                "SELECT candidate_id, rank FROM recommendation_impressions "
                "WHERE run_id=? ORDER BY rank",
                (mixed_run,),
            )
        ] == [(cid, rank) for rank, cid in enumerate(mixed_discover_ids, 9)]
        assert [
            (int(r["candidate_id"]), int(r["rank"]))
            for r in rows(
                "SELECT candidate_id, rank FROM recommendation_evidence_exposures "
                "WHERE run_id=? ORDER BY rank",
                (mixed_run,),
            )
        ] == [(cid, rank) for rank, cid in enumerate(mixed_discover_ids, 9)]

        # Flat /api/recommendations and /api/v1/recommendations/page enforce identical mixed-page contracts
        flat_mixed = client.get(
            "/api/recommendations",
            params={"status": "all", "limit": 8, "offset": 8},
        )
        assert flat_mixed.status_code == 200
        assert flat_mixed.headers.get("x-bookward-has-more") == "false"
        flat_mixed_run = flat_mixed.headers["x-bookward-recommendation-run"]
        for item in flat_mixed.json():
            expected_run = flat_mixed_run if item["status"] == "recommended" else ""
            assert item["recommendation_run_id"] == expected_run

        v1_mixed = client.get(
            "/api/v1/recommendations/page",
            params={"status": "all", "limit": 8, "offset": 8},
            headers=v1_headers,
        )
        assert v1_mixed.status_code == 200
        assert v1_mixed.headers.get("x-bookward-has-more") == "false"
        v1_mixed_run = v1_mixed.json()["recommendation_run_id"]
        for item in v1_mixed.json()["items"]:
            expected_run = v1_mixed_run if item["status"] == "recommended" else ""
            assert item["recommendation_run_id"] == expected_run

        # Default status=None mixed page also keeps run IDs off non-Discover items
        unscoped_mixed = client.get(
            "/api/recommendations/page",
            params={"limit": 8, "offset": 8},
        )
        assert unscoped_mixed.status_code == 200
        unscoped_body = unscoped_mixed.json()
        unscoped_run = unscoped_body["recommendation_run_id"]
        assert unscoped_run != ""
        for item in unscoped_body["items"]:
            expected_run = unscoped_run if item["status"] == "recommended" else ""
            assert item["recommendation_run_id"] == expected_run

        # Submitting empty run_id="" from a mixed-page shortlist card normalizes cleanly
        shortlist_card = mixed_non_discover[0]
        restored = client.post(
            f"/api/recommendations/{shortlist_card['id']}/feedback",
            json={"action": "restore", "run_id": shortlist_card["recommendation_run_id"]},
        )
        assert restored.status_code == 200
        assert client.post(
            f"/api/recommendations/{shortlist_card['id']}/undo",
            json={"decision_id": restored.json()["decision_id"]},
        ).status_code == 200

        # Late mixed page (offset=11, limit=8, status=all): only saved + imported items remain -> zero runs!
        runs_before_tail = row("SELECT COUNT(*) count FROM recommendation_runs")["count"]
        impressions_before_tail = row("SELECT COUNT(*) count FROM recommendation_impressions")["count"]
        exposures_before_tail = row(
            "SELECT COUNT(*) count FROM recommendation_evidence_exposures"
        )["count"]

        non_discover_tail = client.get(
            "/api/recommendations/page",
            params={"status": "all", "limit": 8, "offset": 11},
        )
        assert non_discover_tail.status_code == 200
        assert non_discover_tail.headers.get("x-bookward-has-more") == "false"
        assert "x-bookward-recommendation-run" not in non_discover_tail.headers
        tail_body = non_discover_tail.json()
        assert tail_body["has_more"] is False
        assert tail_body["recommendation_run_id"] == ""
        assert [item["status"] for item in tail_body["items"]] == [
            "saved",
            "saved",
            "saved",
            "imported",
            "imported",
        ]
        assert all(item["recommendation_run_id"] == "" for item in tail_body["items"])
        assert row("SELECT COUNT(*) count FROM recommendation_runs")["count"] == runs_before_tail
        assert (
            row("SELECT COUNT(*) count FROM recommendation_impressions")["count"]
            == impressions_before_tail
        )
        assert (
            row("SELECT COUNT(*) count FROM recommendation_evidence_exposures")["count"]
            == exposures_before_tail
        )


def test_overview_decision_archive_summarizes_visible_rows_beyond_the_page(database):
    with transaction() as con:
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM candidate_quality")
        con.execute("DELETE FROM reads")
        con.execute("DELETE FROM read_metadata")
        candidate_ids = [
            _seed_candidate(
                con,
                title=f"Archive Entry {idx:02d}",
                author=f"Archive Author {idx:02d}",
                score=float(100 - idx),
                genres=[f"Archive Genre {idx:02d}"],
            )
            for idx in range(1, 29)
        ]

        read_excluded_id = candidate_ids[0]
        saved_identity_id = candidate_ids[1]
        saved_duplicate_id = candidate_ids[2]
        shared_isbn = "9780306406157"
        con.execute(
            "INSERT INTO reads(title,author,source) VALUES(?,?,?)",
            ("Archive Entry 01", "Archive Author 01", "manual"),
        )
        con.execute(
            "UPDATE candidates SET status='saved',isbn13=? WHERE id=?",
            (shared_isbn, saved_identity_id),
        )
        con.execute(
            "UPDATE candidates SET isbn13=? WHERE id=?",
            (shared_isbn, saved_duplicate_id),
        )
        rejected_ids = [
            candidate_id
            for candidate_id in candidate_ids
            if candidate_id != saved_identity_id
        ]
        con.executemany(
            "UPDATE candidates SET status='rejected' WHERE id=?",
            [(candidate_id,) for candidate_id in rejected_ids],
        )
        con.executemany(
            "INSERT INTO feedback(candidate_id,action) VALUES(?,'reject')",
            [(candidate_id,) for candidate_id in rejected_ids],
        )

    with TestClient(app, headers=authenticated_headers()) as client:
        all_visible = client.get(
            "/api/recommendations", params={"status": "decisions", "limit": 100}
        )
        assert all_visible.status_code == 200
        all_visible = all_visible.json()
        visible_ids = [item["id"] for item in all_visible]
        assert len(visible_ids) == 25
        assert read_excluded_id not in visible_ids
        assert saved_duplicate_id not in visible_ids

        overview = client.get("/api/overview?decision_limit=2")
        assert overview.status_code == 200
        payload = overview.json()
        assert [item["id"] for item in payload["decisions"]] == visible_ids[:2]
        assert payload["decisions_has_more"] is True
        assert payload["decision_genres"] == [
            f"Archive Genre {idx:02d}" for idx in range(4, 29)
        ]
