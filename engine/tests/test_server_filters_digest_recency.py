import hashlib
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
    app,
    recommendations,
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
    work_num = int.from_bytes(hashlib.sha256(key.encode("utf-8")).digest()[:6], "big") + 100000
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
            f"https://openlibrary.org/works/OL{work_num}W",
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


def test_filtered_discover_applies_full_pool_cache_before_pagination(database, monkeypatch):
    from afterword_engine import llm_reranker

    monkeypatch.setattr(settings, "exploration_enabled", False)
    with transaction() as con:
        con.execute("DELETE FROM candidates")
        base_first = _seed_candidate(
            con, title="Quasar Cipher", author="A. Reader", score=100, genres=["Sci-fi"]
        )
        cached_first = _seed_candidate(
            con, title="Quasar Beacon", author="B. Reader", score=99.5, genres=["Sci-fi"]
        )
        unmatched = _seed_candidate(
            con, title="Distant Station", author="C. Reader", score=98, genres=["Sci-fi"]
        )
        con.execute(
            "INSERT OR REPLACE INTO settings(key, value) VALUES ('llm_rerank_enabled', '1')"
        )
        con.execute(
            "INSERT OR REPLACE INTO settings(key, value) VALUES ('llm_rerank_api_key', ?)",
            (seal("test-cache-key"),),
        )

    def cached_rerank(reads, candidates, **kwargs):
        by_id = {item["id"]: item for item in candidates}
        assert set(by_id) == {base_first, cached_first, unmatched}
        return [by_id[unmatched], by_id[cached_first], by_id[base_first]], {
            "applied": True,
            "cached": True,
        }

    monkeypatch.setattr(llm_reranker, "try_cached_rerank", cached_rerank)
    with TestClient(app, headers=authenticated_headers()) as client:
        for offset, expected in enumerate([cached_first, base_first]):
            response = client.get(
                "/api/recommendations",
                params={"status": "recommended", "search": "quasar", "limit": 1, "offset": offset},
            )
            assert response.status_code == 200
            assert [item["id"] for item in response.json()] == [expected]
            assert response.headers["X-Bookward-Has-More"] == ("true" if offset == 0 else "false")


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

        filtered = client.get(
            "/api/recommendations",
            params={"status": "recommended", "limit": 4, "search": "isako"},
        )
        assert filtered.status_code == 200
        assert len(filtered.json()) == 1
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
        assert empty_filtered.headers.get("X-Bookward-Recommendation-Run") is None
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

    direct_resp = Response()
    direct_page = recommendations(direct_resp, status="recommended", limit=8, offset=0)
    assert len(direct_page) == 8
    assert direct_resp.headers.get("X-Bookward-Has-More") == "true"
    assert direct_resp.headers.get("X-Bookward-Recommendation-Run", "") != ""
    direct_v1_resp = Response()
    direct_v1_page = api_recommendations(
        direct_v1_resp, status="recommended", limit=8, offset=0
    )
    assert len(direct_v1_page) == 8
    assert direct_v1_resp.headers.get("X-Bookward-Has-More") == "true"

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

        # Duplicate /page routes are absent; /api/recommendations and /api/v1/recommendations are the single contract.
        assert client.get("/api/recommendations/page").status_code == 404

        deferred_page = client.get(
            "/api/recommendations",
            params={"status": "maybe_later", "limit": 24, "offset": 0},
        )
        assert deferred_page.status_code == 200
        deferred_items = deferred_page.json()
        assert isinstance(deferred_items, list)
        assert len(deferred_items) == 6
        assert all(item["status"] == "maybe_later" for item in deferred_items)
        assert all(item["recommendation_run_id"] == "" for item in deferred_items)
        assert deferred_page.headers.get("x-bookward-has-more") == "false"
        assert "x-bookward-recommendation-run" not in deferred_page.headers

        runs_before = row("SELECT COUNT(*) count FROM recommendation_runs")["count"]
        impressions_before = row("SELECT COUNT(*) count FROM recommendation_impressions")["count"]

        page_one = client.get(
            "/api/recommendations",
            params={
                "status": "recommended",
                "limit": 8,
                "offset": 0,
                "genre": "Space Opera",
            },
        )
        assert page_one.status_code == 200
        page_one_items = page_one.json()
        assert isinstance(page_one_items, list)
        run_one = page_one.headers.get("x-bookward-recommendation-run") or ""
        assert run_one != ""
        assert page_one.headers.get("x-bookward-has-more") == "true"
        assert len(page_one_items) == 8
        assert all(item["recommendation_run_id"] == run_one for item in page_one_items)
        page_one_ids = [int(item["id"]) for item in page_one_items]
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
            "/api/recommendations",
            params={
                "status": "recommended",
                "limit": 8,
                "offset": 8,
                "genre": "Space Opera",
                "seed_run_id": run_one,
            },
        )
        assert page_two_res.status_code == 200
        assert page_two_res.headers.get("x-bookward-has-more") == "true"
        page_two_items = page_two_res.json()
        run_two = page_two_res.headers.get("x-bookward-recommendation-run") or ""
        assert run_two != ""
        assert run_two != run_one
        assert len(page_two_items) == 8
        assert all(item["recommendation_run_id"] == run_two for item in page_two_items)
        page_two_ids = [int(item["id"]) for item in page_two_items]
        run_one_meta = json.loads(
            row("SELECT metadata FROM recommendation_runs WHERE id=?", (run_one,))["metadata"]
        )
        run_two_meta = json.loads(
            row("SELECT metadata FROM recommendation_runs WHERE id=?", (run_two,))["metadata"]
        )
        assert run_two_meta["offset"] == 8
        assert run_two_meta["exploration_seed"] == run_one_meta["exploration_seed"]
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

        # Exact-full final page (offset=12, limit=8 out of 20 matching Space Opera candidates):
        # returns exactly 8 items AND X-Bookward-Has-More: "false".
        exact_full_final = client.get(
            "/api/recommendations",
            params={
                "status": "recommended",
                "limit": 8,
                "offset": 12,
                "genre": "Space Opera",
                "seed_run_id": run_one,
            },
        )
        assert exact_full_final.status_code == 200
        assert exact_full_final.headers.get("x-bookward-has-more") == "false"
        exact_full_items = exact_full_final.json()
        assert len(exact_full_items) == 8
        exact_full_run = exact_full_final.headers["x-bookward-recommendation-run"]
        assert all(item["recommendation_run_id"] == exact_full_run for item in exact_full_items)

        page_three_res = client.get(
            "/api/recommendations",
            params={
                "status": "recommended",
                "limit": 8,
                "offset": 16,
                "genre": "Space Opera",
                "seed_run_id": run_one,
            },
        )
        assert page_three_res.status_code == 200
        assert page_three_res.headers.get("x-bookward-has-more") == "false"
        page_three_items = page_three_res.json()
        run_three = page_three_res.headers["x-bookward-recommendation-run"]
        assert len(page_three_items) == 4
        page_three_ids = [int(item["id"]) for item in page_three_items]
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
            "/api/recommendations",
            params={
                "status": "recommended",
                "limit": 8,
                "offset": 24,
                "genre": "Space Opera",
            },
        )
        assert exhausted.status_code == 200
        assert exhausted.json() == []
        assert exhausted.headers.get("x-bookward-has-more") == "false"
        assert "x-bookward-recommendation-run" not in exhausted.headers

        zero_match = client.get(
            "/api/recommendations",
            params={
                "status": "recommended",
                "limit": 8,
                "offset": 0,
                "search": "unmatched-quasar-token",
            },
        )
        assert zero_match.status_code == 200
        assert zero_match.json() == []
        assert zero_match.headers.get("x-bookward-has-more") == "false"
        assert "x-bookward-recommendation-run" not in zero_match.headers
        assert row("SELECT COUNT(*) count FROM recommendation_runs")["count"] == runs_after_three
        assert (
            row("SELECT COUNT(*) count FROM recommendation_impressions")["count"]
            == impressions_after_three
        )

        token = client.post(
            "/api/settings/api-tokens", json={"name": "Pagination Reader"}
        ).json()["token"]
        assert (
            client.get(
                "/api/v1/recommendations/page",
                headers={"Authorization": f"Bearer {token}"},
            ).status_code
            == 404
        )
        v1_flat = client.get(
            "/api/v1/recommendations",
            params={"status": "recommended", "limit": 8, "offset": 8, "genre": "Space Opera"},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert v1_flat.status_code == 200
        assert isinstance(v1_flat.json(), list)
        assert len(v1_flat.json()) == 8
        assert v1_flat.headers.get("x-bookward-has-more") == "true"
        v1_run = v1_flat.headers.get("x-bookward-recommendation-run") or ""
        assert v1_run != ""
        v1_exact_final = client.get(
            "/api/v1/recommendations",
            params={
                "status": "recommended",
                "limit": 8,
                "offset": 12,
                "genre": "Space Opera",
                "seed_run_id": v1_run,
            },
            headers={"Authorization": f"Bearer {token}"},
        )
        assert v1_exact_final.status_code == 200
        assert v1_exact_final.headers.get("x-bookward-has-more") == "false"
        assert len(v1_exact_final.json()) == 8


def test_mixed_status_pages_restrict_run_ids_and_offset_ranks_to_discover_items(database):
    from afterword_engine.learning import create_recommendation_run

    recommended_ids: list[int] = []
    saved_ids: list[int] = []
    imported_ids: list[int] = []
    new_ids: list[int] = []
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
        new_ids.append(
            _seed_candidate(
                con,
                title="Unscored Intake 01",
                author="Intake Author 01",
                score=91.0,
                status="new",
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
    with pytest.raises(ValueError, match="shortlist, imported, or archived"):
        create_recommendation_run(
            [{"id": imported_ids[0], "score": 95, "status": "imported"}],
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
            "/api/recommendations",
            params={"status": "all", "limit": 8, "offset": 0},
        )
        assert first_res.status_code == 200
        assert first_res.headers.get("x-bookward-has-more") == "true"
        first_items = first_res.json()
        first_run = first_res.headers.get("x-bookward-recommendation-run") or ""
        assert first_run != ""
        assert [item["status"] for item in first_items] == ["recommended"] * 8
        assert all(item["recommendation_run_id"] == first_run for item in first_items)
        first_ids = [int(item["id"]) for item in first_items]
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

        # Page 2 (offset=8, limit=8, status=all): 3 remaining Discover items + 3 saved + 2 imported (1 new remains -> has_more="true")
        mixed_res = client.get(
            "/api/recommendations",
            params={"status": "all", "limit": 8, "offset": 8, "seed_run_id": first_run},
        )
        assert mixed_res.status_code == 200
        assert mixed_res.headers.get("x-bookward-has-more") == "true"
        mixed_items = mixed_res.json()
        mixed_run = mixed_res.headers.get("x-bookward-recommendation-run") or ""
        assert mixed_run != ""
        assert len(mixed_items) == 8

        mixed_discover = [
            item for item in mixed_items if item["status"] == "recommended"
        ]
        mixed_non_discover = [
            item for item in mixed_items if item["status"] != "recommended"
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

        # /api/v1/recommendations enforces identical mixed-page contracts
        v1_mixed = client.get(
            "/api/v1/recommendations",
            params={"status": "all", "limit": 8, "offset": 8},
            headers=v1_headers,
        )
        assert v1_mixed.status_code == 200
        assert v1_mixed.headers.get("x-bookward-has-more") == "true"
        v1_mixed_run = v1_mixed.headers["x-bookward-recommendation-run"]
        for item in v1_mixed.json():
            expected_run = v1_mixed_run if item["status"] == "recommended" else ""
            assert item["recommendation_run_id"] == expected_run

        # Default status=None mixed page also keeps run IDs off non-Discover (saved and new) items
        unscoped_mixed = client.get(
            "/api/recommendations",
            params={"limit": 8, "offset": 8},
        )
        assert unscoped_mixed.status_code == 200
        unscoped_items = unscoped_mixed.json()
        unscoped_run = unscoped_mixed.headers.get("x-bookward-recommendation-run") or ""
        assert unscoped_run != ""
        assert any(item["status"] == "new" for item in unscoped_items)
        for item in unscoped_items:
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

        # Pages with no new exposures:
        # 1) Intermediate non-Discover page (offset=11, limit=3, status=all): saved items with has_more="true"
        # 2) Terminal non-Discover page (offset=14, limit=8, status=all): imported + new items with has_more="false"
        runs_before_tail = row("SELECT COUNT(*) count FROM recommendation_runs")["count"]
        impressions_before_tail = row("SELECT COUNT(*) count FROM recommendation_impressions")["count"]
        exposures_before_tail = row(
            "SELECT COUNT(*) count FROM recommendation_evidence_exposures"
        )["count"]

        non_discover_mid = client.get(
            "/api/recommendations",
            params={"status": "all", "limit": 3, "offset": 11, "seed_run_id": first_run},
        )
        assert non_discover_mid.status_code == 200
        assert non_discover_mid.headers.get("x-bookward-has-more") == "true"
        assert "x-bookward-recommendation-run" not in non_discover_mid.headers
        mid_items = non_discover_mid.json()
        assert [item["status"] for item in mid_items] == ["saved", "saved", "saved"]
        assert all(item["recommendation_run_id"] == "" for item in mid_items)

        non_discover_tail = client.get(
            "/api/recommendations",
            params={"status": "all", "limit": 8, "offset": 14, "seed_run_id": first_run},
        )
        assert non_discover_tail.status_code == 200
        assert non_discover_tail.headers.get("x-bookward-has-more") == "false"
        assert "x-bookward-recommendation-run" not in non_discover_tail.headers
        tail_items = non_discover_tail.json()
        assert [item["status"] for item in tail_items] == ["imported", "imported", "new"]
        assert all(item["recommendation_run_id"] == "" for item in tail_items)
        assert row("SELECT COUNT(*) count FROM recommendation_runs")["count"] == runs_before_tail
        assert (
            row("SELECT COUNT(*) count FROM recommendation_impressions")["count"]
            == impressions_before_tail
        )
        assert (
            row("SELECT COUNT(*) count FROM recommendation_evidence_exposures")["count"]
            == exposures_before_tail
        )


def test_continuation_pages_attribute_outcomes_to_exact_run_and_scope_seed_ownership(database):
    from afterword_engine import evaluation

    recommended_ids: list[int] = []
    saved_ids: list[int] = []
    with transaction() as con:
        con.execute("DELETE FROM candidates")
        for idx in range(1, 13):
            recommended_ids.append(
                _seed_candidate(
                    con,
                    title=f"Slate Candidate {idx:02d}",
                    author=f"Slate Author {idx:02d}",
                    score=float(100 - idx),
                    status="recommended",
                    genres=["Speculative"],
                )
            )
        for idx in range(1, 3):
            saved_ids.append(
                _seed_candidate(
                    con,
                    title=f"Shortlist Holdover {idx:02d}",
                    author=f"Shortlist Author {idx:02d}",
                    score=float(85 - idx),
                    status="saved",
                    genres=["Speculative"],
                )
            )
        saved_ids.append(
            _seed_candidate(
                con,
                title="Unscored Intake 01",
                author="Intake Author 01",
                score=0.0,
                status="new",
                genres=["Speculative"],
            )
        )

    headers_session_a = authenticated_headers()
    headers_session_b = authenticated_headers()

    with TestClient(app, headers=headers_session_a) as client_a:
        # 1. SSR overview slice: 4 Discover exposures (Run 1) + 3 saved items
        overview = client_a.get("/api/overview?recommendation_limit=4").json()
        run_ssr = overview["recommendation_run_id"]
        assert run_ssr != ""
        assert overview["recommendations_has_more"] is True
        ssr_discover = [
            item for item in overview["recommendations"] if item["status"] == "recommended"
        ]
        ssr_saved = [
            item for item in overview["recommendations"] if item["status"] != "recommended"
        ]
        assert len(ssr_discover) == 4
        assert len(ssr_saved) == 3
        assert all(item["recommendation_run_id"] == run_ssr for item in ssr_discover)
        assert all(item["recommendation_run_id"] == "" for item in ssr_saved)

        # 2. Exact-full final Discover page (12 recommended total: offset=4, limit=8 -> 8 items, has_more=false)
        full_final = client_a.get(
            "/api/recommendations",
            params={"status": "recommended", "limit": 8, "offset": 4, "seed_run_id": run_ssr},
        )
        assert full_final.status_code == 200
        assert full_final.headers.get("x-bookward-has-more") == "false"
        run_final = full_final.headers["x-bookward-recommendation-run"]
        final_items = full_final.json()
        assert len(final_items) == 8
        assert all(item["recommendation_run_id"] == run_final for item in final_items)

        # 3. Mixed status=all page (offset=10, limit=4 -> 2 recommended + 2 saved, has_more=true)
        mixed_page = client_a.get(
            "/api/recommendations",
            params={"status": "all", "limit": 4, "offset": 10, "seed_run_id": run_ssr},
        )
        assert mixed_page.status_code == 200
        assert mixed_page.headers.get("x-bookward-has-more") == "true"
        run_mixed = mixed_page.headers["x-bookward-recommendation-run"]
        mixed_items = mixed_page.json()
        mixed_rec = [item for item in mixed_items if item["status"] == "recommended"]
        mixed_shortlist = [item for item in mixed_items if item["status"] != "recommended"]
        assert len(mixed_rec) == 2
        assert len(mixed_shortlist) == 2

        # 4. Page with no new exposures (offset=12, limit=3 -> 3 saved items, has_more=false, no run)
        no_exposure = client_a.get(
            "/api/recommendations",
            params={"status": "all", "limit": 3, "offset": 12, "seed_run_id": run_ssr},
        )
        assert no_exposure.status_code == 200
        assert no_exposure.headers.get("x-bookward-has-more") == "false"
        assert "x-bookward-recommendation-run" not in no_exposure.headers
        assert len(no_exposure.json()) == 3
        assert all(item["recommendation_run_id"] == "" for item in no_exposure.json())

        # Caller-scoped seed ownership: Session A reuses run_ssr's exploration_seed; Session B cannot borrow run_ssr!
        seed_ssr = json.loads(
            row("SELECT metadata FROM recommendation_runs WHERE id=?", (run_ssr,))["metadata"]
        )["exploration_seed"]
        seed_final = json.loads(
            row("SELECT metadata FROM recommendation_runs WHERE id=?", (run_final,))["metadata"]
        )["exploration_seed"]
        assert seed_final == seed_ssr

        cross_session = client_a.get(
            "/api/recommendations",
            params={"status": "recommended", "limit": 4, "offset": 4, "seed_run_id": run_ssr},
            headers=headers_session_b,
        )
        assert cross_session.status_code == 200
        run_cross = cross_session.headers["x-bookward-recommendation-run"]
        seed_cross = json.loads(
            row("SELECT metadata FROM recommendation_runs WHERE id=?", (run_cross,))["metadata"]
        )["exploration_seed"]
        assert seed_cross != seed_ssr

        ssr_only_id = int(ssr_discover[0]["id"])
        final_only_id = int(final_items[0]["id"])
        mixed_rec_id = int(mixed_rec[0]["id"])
        shortlist_id = int(mixed_shortlist[0]["id"])
        corrupted_shortlist_id = int(mixed_shortlist[1]["id"])

        # Seed a legacy/corrupted non-Discover impression + exposure row for corrupted_shortlist_id
        # on run_mixed with candidate_snapshot_json status="saved" to verify attribution & evaluation exclude it!
        with transaction() as con:
            con.execute(
                """
                INSERT INTO recommendation_impressions (run_id, candidate_id, rank, score, propensity)
                VALUES (?, ?, 99, 80.0, 1.0)
                """,
                (run_mixed, corrupted_shortlist_id),
            )
            con.execute(
                """
                INSERT INTO recommendation_evidence_exposures (
                    run_id, candidate_id, identity_hash, rank, score, propensity,
                    presented_at, candidate_snapshot_json, snapshot_status
                ) VALUES (?, ?, 'corrupted-hash', 99, 80.0, 1.0, '2026-12-01 00:00:00', ?, 'complete')
                """,
                (run_mixed, corrupted_shortlist_id, json.dumps({"id": corrupted_shortlist_id, "status": "saved"})),
            )

        assert all(
            int(item["candidate_id"]) != corrupted_shortlist_id
            for item in evaluation.load_rows(database)
        )

        corrupted_explicit = client_a.post(
            f"/api/recommendations/{corrupted_shortlist_id}/feedback",
            json={"action": "reject", "run_id": run_mixed},
        )
        assert corrupted_explicit.status_code == 200

        corrupted_implicit = client_a.post(
            f"/api/recommendations/{corrupted_shortlist_id}/feedback",
            json={"action": "reject"},
        )
        assert corrupted_implicit.status_code == 200
        corrupted_read = client_a.post(
            f"/api/recommendations/{corrupted_shortlist_id}/read",
            json={"rating": 5},
        )
        assert corrupted_read.status_code == 200
        assert (
            row(
                "SELECT COUNT(*) count FROM recommendation_outcomes o "
                "JOIN recommendation_impressions i ON i.id = o.impression_id "
                "WHERE i.candidate_id=?",
                (corrupted_shortlist_id,),
            )["count"]
            == 0
        )

        save_ssr = client_a.post(
            f"/api/recommendations/{ssr_only_id}/feedback",
            json={"action": "save", "run_id": run_ssr},
        )
        assert save_ssr.status_code == 200

        reject_final = client_a.post(
            f"/api/recommendations/{final_only_id}/feedback",
            json={"action": "reject", "run_id": run_final},
        )
        assert reject_final.status_code == 200

        telemetry_mixed = client_a.post(
            "/api/telemetry/events",
            json={
                "events": [
                    {
                        "event_key": "ui-mixed-expand-0001",
                        "candidate_id": mixed_rec_id,
                        "event_type": "detail_open",
                        "run_id": run_mixed,
                    }
                ]
            },
        )
        assert telemetry_mixed.status_code == 200

        # Mismatched explicit run_id for a candidate not exposed in run_final fails closed (400)
        # and never attaches outcomes to run_final or run_ssr!
        mismatched = client_a.post(
            f"/api/recommendations/{ssr_discover[1]['id']}/feedback",
            json={"action": "save", "run_id": run_final},
        )
        assert mismatched.status_code == 400
        assert "does not contain this candidate" in mismatched.json()["detail"]
        assert (
            row(
                "SELECT COUNT(*) count FROM recommendation_outcomes o "
                "JOIN recommendation_impressions i ON i.id = o.impression_id "
                "WHERE i.candidate_id=?",
                (int(ssr_discover[1]["id"]),),
            )["count"]
            == 0
        )

        # Shortlist card marked read without prior Discover exposure records zero recommendation_outcomes
        mark_shortlist_read = client_a.post(
            f"/api/recommendations/{shortlist_id}/read",
            json={"rating": 5},
        )
        assert mark_shortlist_read.status_code == 200
        assert (
            row(
                "SELECT COUNT(*) count FROM recommendation_outcomes o "
                "JOIN recommendation_impressions i ON i.id = o.impression_id "
                "WHERE i.candidate_id=?",
                (shortlist_id,),
            )["count"]
            == 0
        )

        # Verify exact run attribution on SSR save, Final reject, and Mixed telemetry
        ssr_outcome = row(
            "SELECT i.run_id, o.label FROM recommendation_outcomes o "
            "JOIN recommendation_impressions i ON i.id = o.impression_id "
            "WHERE i.candidate_id=?",
            (ssr_only_id,),
        )
        assert ssr_outcome["run_id"] == run_ssr
        assert float(ssr_outcome["label"]) == 1.0

        final_outcome = row(
            "SELECT i.run_id, o.label FROM recommendation_outcomes o "
            "JOIN recommendation_impressions i ON i.id = o.impression_id "
            "WHERE i.candidate_id=?",
            (final_only_id,),
        )
        assert final_outcome["run_id"] == run_final
        assert float(final_outcome["label"]) == 0.0

        mixed_event = row(
            "SELECT run_id FROM recommendation_events WHERE event_key='ui-mixed-expand-0001'"
        )
        assert mixed_event["run_id"] == run_mixed


def test_filtered_recommendations_diversify_after_filtering_preserve_pagination_and_omit_excluded_genre_variety_notes(
    database, monkeypatch
):
    from afterword_engine.identity import book_row_author_identity_keys
    from afterword_engine.main import tracked_recommendations

    with transaction() as con:
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM candidate_quality")
        # Seed 3 top-scoring Cyber Noir books by the same author so unfiltered global
        # diversification swaps the highest-scoring Space Opera book (Book 4) into rank 3
        # with an author-repeat variety note on unfiltered views.
        c1 = _seed_candidate(
            con,
            title="Noir Repeat One",
            author="Noir Crowder",
            score=99.0,
            genres=["Cyber Noir"],
        )
        c2 = _seed_candidate(
            con,
            title="Noir Repeat Two",
            author="Noir Crowder",
            score=98.5,
            genres=["Cyber Noir"],
        )
        c3 = _seed_candidate(
            con,
            title="Noir Repeat Three",
            author="Noir Crowder",
            score=98.0,
            genres=["Cyber Noir"],
        )
        # Seed Space Opera books: 3 books sharing contributor "A. B. Spacer" across initials,
        # role notes, and co-authors, followed by distinct Space Opera authors so post-filter
        # diversification caps A. B. Spacer at 2 in the Space Opera top-8 without giving the
        # first Space Opera book a stale Cyber Noir variety note!
        s1 = _seed_candidate(
            con,
            title="Starlight Frontier One",
            author="A. B. Spacer (Goodreads Author)",
            score=97.5,
            genres=["Space Opera"],
            description="Galactic armada expedition alpha.",
        )
        s2 = _seed_candidate(
            con,
            title="Starlight Frontier Two",
            author="A.B. Spacer & CoPilot One",
            score=97.0,
            genres=["Space Opera"],
            description="Galactic armada expedition beta.",
        )
        s3 = _seed_candidate(
            con,
            title="Starlight Frontier Three",
            author="A. B. Spacer, Jr.",
            score=96.2,
            genres=["Space Opera"],
            description="Galactic armada expedition gamma.",
        )
        orbit_scores = (97.2, 96.8, 96.6, 96.4, 96.0, 95.8, 95.6)
        others = []
        for idx, orbit_score in enumerate(orbit_scores, start=1):
            others.append(
                _seed_candidate(
                    con,
                    title=f"Independent Orbit {idx}",
                    author=f"Orbit Writer {idx}",
                    score=orbit_score,
                    genres=["Space Opera"],
                    description=f"Galactic armada independent voyage {idx}.",
                )
            )
        all_ids = [c1, c2, c3, s1, s2, s3, *others]

    # Orthogonal cached vectors ensure only contributor-repeat swaps occur, with zero embedder calls.
    vectors = {cid: [0.0] * len(all_ids) for cid in all_ids}
    for pos, cid in enumerate(all_ids):
        vectors[cid][pos] = 1.0
    monkeypatch.setattr(
        "afterword_engine.main.load_cached_candidate_vectors",
        lambda items, connection=None: vectors,
    )
    monkeypatch.setattr(
        "afterword_engine.main.get_embedder",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("Serving must never instantiate an embedder")
        ),
    )

    # Unfiltered slate promotes s1 into slot 3 with a variety note because Noir Crowder had 3 books.
    unfiltered, _ = tracked_recommendations(status="recommended", limit=8, offset=0)
    unfiltered_s1 = next(item for item in unfiltered if item["id"] == s1)
    assert any("Moved up for variety" in line for line in unfiltered_s1["explanation"])

    # Enable LLM reranking in settings and guard httpx clients so filtered queries prove zero external LLM calls.
    import httpx

    with transaction() as con:
        for key, value, secret in (
            ("llm_rerank_enabled", "1", 0),
            ("llm_rerank_api_url", "https://api.openai.com/v1", 0),
            ("llm_rerank_model", "gpt-4o-mini", 0),
            ("llm_rerank_api_key", seal("sk-test-filtered-never-called"), 1),
        ):
            con.execute(
                "INSERT INTO settings(key, value, secret) VALUES(?, ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value, secret=excluded.secret",
                (key, value, secret),
            )
    monkeypatch.setattr(
        httpx,
        "Client",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("Filtered serving must never call external LLM reranker")
        ),
    )
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("Filtered serving must never call external LLM reranker")
        ),
    )

    # Filtered genre query computes full-pool summary BEFORE filtering and diversifies AFTER filtering.
    pool_summary: dict = {}
    filtered_full, _ = tracked_recommendations(
        status="recommended",
        limit=20,
        offset=0,
        genre="Space Opera",
        pool_summary=pool_summary,
    )
    assert pool_summary["recommended_total"] == len(all_ids)
    assert pool_summary["recommendation_genres"] == ["Cyber Noir", "Space Opera"]

    # s1 is #1 in Space Opera, so it was NOT moved up in Space Opera and carries ZERO excluded-genre variety notes!
    assert filtered_full[0]["id"] == s1
    assert not any(
        "Moved up for variety" in line for line in filtered_full[0]["explanation"]
    )

    # Filtered top-8 caps normalized contributor "ab spacer" at 2 (pushing s3 out of top-8 within MAX_DISPLACEMENT=3)
    # and promotes Independent Orbit 5 & 6 with variety notes.
    top_eight = filtered_full[:8]
    spacer_in_top_eight = [
        item["id"]
        for item in top_eight
        if "ab spacer" in book_row_author_identity_keys(item)
    ]
    assert spacer_in_top_eight == [s1, s2]
    assert top_eight[6]["id"] == others[4]
    assert top_eight[7]["id"] == others[5]
    assert any("Moved up for variety" in line for line in top_eight[6]["explanation"])

    # Filtered pagination matches the diversified filtered order across page boundaries.
    page_one, _ = tracked_recommendations(
        status="recommended", limit=4, offset=0, genre="Space Opera"
    )
    page_two, _ = tracked_recommendations(
        status="recommended", limit=4, offset=4, genre="Space Opera"
    )
    assert [item["id"] for item in page_one] + [item["id"] for item in page_two] == [
        item["id"] for item in top_eight
    ]

    # Search filter also diversifies matching results after filtering.
    searched, _ = tracked_recommendations(
        status="recommended", limit=8, offset=0, search="galactic armada"
    )
    assert [item["id"] for item in searched] == [item["id"] for item in top_eight]


def test_filtered_slate_maintains_stable_rank_and_diversity_with_mixed_coauthor_identities(
    database, monkeypatch
):
    from afterword_engine.identity import book_row_author_identity_keys
    from afterword_engine.main import tracked_recommendations

    monkeypatch.setattr(settings, "exploration_enabled", False)

    with transaction() as con:
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM candidate_quality")

        # Higher-scoring Cyber Noir books by A. B. Meridian should not consume
        # Meridian's 2-book cap inside the Space Opera filtered slate.
        n1 = _seed_candidate(
            con,
            title="Noir Prologue 1",
            author="A. B. Meridian",
            score=99.5,
            genres=["Cyber Noir"],
            description="Rain-slicked neon investigation.",
        )
        n2 = _seed_candidate(
            con,
            title="Noir Prologue 2",
            author="A.B. Meridian & V. K. Cipher",
            score=99.0,
            genres=["Cyber Noir"],
            description="Rain-slicked neon investigation.",
        )

        # Space Opera pool with mixed co-author spellings, secondary co-author
        # saturation ("cd relay" reaches 2 books via m2 + r1), and tied scores.
        m1 = _seed_candidate(
            con,
            title="Meridian Drift 1",
            author="A. B. Meridian (Goodreads Author)",
            score=98.0,
            genres=["Space Opera"],
            description="Deep fleet expedition across uncharted relays.",
        )
        m2 = _seed_candidate(
            con,
            title="Relay Horizon",
            author="C. D. Relay & A.B. Meridian",
            score=97.5,
            genres=["Space Opera"],
            description="Deep fleet expedition across uncharted relays.",
        )
        r1 = _seed_candidate(
            con,
            title="Relay Solo Command",
            author="C.D. Relay (Author)",
            score=97.0,
            genres=["Space Opera"],
            description="Deep fleet expedition across uncharted relays.",
        )
        lead_1 = _seed_candidate(
            con,
            title="Anchor Station",
            author="U. V. Anchor",
            score=96.8,
            genres=["Space Opera"],
            description="Deep fleet expedition across uncharted relays.",
        )
        lead_2 = _seed_candidate(
            con,
            title="Harbor Array",
            author="W. X. Harbor",
            score=96.6,
            genres=["Space Opera"],
            description="Deep fleet expedition across uncharted relays.",
        )
        lead_3 = _seed_candidate(
            con,
            title="Citadel Ring",
            author="Y. Z. Citadel",
            score=96.4,
            genres=["Space Opera"],
            description="Deep fleet expedition across uncharted relays.",
        )
        # Slot 7 (index 6): 3rd book for "ab meridian" -> swaps out of top-8.
        m3 = _seed_candidate(
            con,
            title="Meridian Beacon",
            author="A. B. Meridian, Jr. with E. F. Beacon",
            score=96.2,
            genres=["Space Opera"],
            description="Deep fleet expedition across uncharted relays.",
        )
        # Slot 8 (index 7): 3rd book for "cd relay" -> must NOT be chosen to
        # replace m3, and must itself swap out when slot 8 is evaluated.
        r2 = _seed_candidate(
            con,
            title="Relay Prism Accord",
            author="G. H. Prism & C. D. Relay",
            score=96.0,
            genres=["Space Opera"],
            description="Deep fleet expedition across uncharted relays.",
        )
        # Tied-score eligible replacements to verify deterministic rank order.
        tie_a = _seed_candidate(
            con,
            title="Independent Starlane Alpha",
            author="H. J. Solis",
            score=95.0,
            genres=["Space Opera"],
            description="Deep fleet expedition across uncharted relays.",
        )
        tie_b = _seed_candidate(
            con,
            title="Independent Starlane Beta",
            author="K. L. Vance & M. N. Tor",
            score=95.0,
            genres=["Space Opera"],
            description="Deep fleet expedition across uncharted relays.",
        )
        tail_1 = _seed_candidate(
            con,
            title="Independent Starlane Gamma",
            author="P. Q. Arden",
            score=94.5,
            genres=["Space Opera"],
            description="Deep fleet expedition across uncharted relays.",
        )

    all_ids = [
        n1,
        n2,
        m1,
        m2,
        r1,
        lead_1,
        lead_2,
        lead_3,
        m3,
        r2,
        tie_a,
        tie_b,
        tail_1,
    ]
    vectors = {cid: [0.0] * len(all_ids) for cid in all_ids}
    for pos, cid in enumerate(all_ids):
        vectors[cid][pos] = 1.0
    monkeypatch.setattr(
        "afterword_engine.main.load_cached_candidate_vectors",
        lambda items, connection=None: vectors,
    )

    first_full, _ = tracked_recommendations(
        status="recommended", limit=20, offset=0, genre="Space Opera"
    )
    second_full, _ = tracked_recommendations(
        status="recommended", limit=20, offset=0, genre="Space Opera"
    )
    full_ids = [item["id"] for item in first_full]
    assert full_ids == [item["id"] for item in second_full]
    assert len(full_ids) == 11

    # Meridian's first two Space Opera books stay at #1 and #2 despite n1/n2 in Cyber Noir;
    # m3 and r2 at indices 6 and 7 swap out for tie_b and tie_a (recommendation_list breaks
    # tied scores by id DESC, and diversify_discovery_slate preserves that input order)
    # without promoting r2 (saturated "cd relay") into slot 7.
    assert full_ids[:8] == [m1, m2, r1, lead_1, lead_2, lead_3, tie_b, tie_a]
    assert full_ids[8:] == [m3, r2, tail_1]

    top_eight = first_full[:8]
    contributor_counts: dict[str, int] = {}
    for item in top_eight:
        for key in book_row_author_identity_keys(item):
            contributor_counts[key] = contributor_counts.get(key, 0) + 1
    assert contributor_counts["ab meridian"] == 2
    assert contributor_counts["cd relay"] == 2
    assert all(count <= 2 for count in contributor_counts.values())

    # Paginated filtered slates preserve exact rank stability and contiguous impression positions.
    page_1, run_1 = tracked_recommendations(
        status="recommended", limit=4, offset=0, genre="Space Opera"
    )
    page_2, run_2 = tracked_recommendations(
        status="recommended", limit=4, offset=4, genre="Space Opera"
    )
    page_3, run_3 = tracked_recommendations(
        status="recommended", limit=4, offset=8, genre="Space Opera"
    )
    paged_ids = [item["id"] for item in [*page_1, *page_2, *page_3]]
    assert paged_ids == full_ids

    with transaction() as con:
        ranks_1 = [
            r["rank"]
            for r in con.execute(
                "SELECT rank FROM recommendation_impressions WHERE run_id=? ORDER BY rank",
                (run_1,),
            ).fetchall()
        ]
        ranks_2 = [
            r["rank"]
            for r in con.execute(
                "SELECT rank FROM recommendation_impressions WHERE run_id=? ORDER BY rank",
                (run_2,),
            ).fetchall()
        ]
        ranks_3 = [
            r["rank"]
            for r in con.execute(
                "SELECT rank FROM recommendation_impressions WHERE run_id=? ORDER BY rank",
                (run_3,),
            ).fetchall()
        ]
    assert ranks_1 == [1, 2, 3, 4]
    assert ranks_2 == [5, 6, 7, 8]
    assert ranks_3 == [9, 10, 11]


def test_rescored_additional_authors_candidates_update_weekly_digest_preview(database):
    import asyncio
    from afterword_engine.digest import digest_preview
    from afterword_engine.scoring import score_all

    with transaction() as con:
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM candidate_quality")
        con.execute("DELETE FROM reads")
        con.execute(
            "INSERT INTO reads(title, author, additional_authors, rating, read_at, source) "
            "VALUES('Good Omens', 'Neil Gaiman', 'Terry Pratchett', 5, '2026-05-01', 'goodreads_csv')"
        )
        for idx in range(1, 5):
            con.execute(
                "INSERT INTO reads(title, author, rating, read_at, source) VALUES(?, ?, 3, '2026-04-01', 'goodreads_csv')",
                (f"Neutral Read {idx}", f"Neutral Author {idx}"),
            )
        coauthor_cid = _seed_candidate(
            con,
            title="Going Postal",
            author="Terry Pratchett (Goodreads Author)",
            score=0.0,
            genres=["Fantasy"],
            status="new",
        )
        other_cid = _seed_candidate(
            con,
            title="Unrelated Fantasy",
            author="Different Fantasy Writer",
            score=0.0,
            genres=["Fantasy"],
            status="new",
        )

    class _ConstantEmbedder:
        name = "local"
        model = "digest-coauthor-test"

        async def embed(self, texts):
            return [[1.0, 0.0] for _ in texts]

    assert asyncio.run(score_all(embedder=_ConstantEmbedder())) == 2

    preview = digest_preview(
        {
            "digest_minimum_score": 0,
            "digest_maximum_books": 5,
            "digest_only_new": False,
        }
    )
    assert [item["id"] for item in preview["items"][:2]] == [coauthor_cid, other_cid]
    assert preview["items"][0]["score"] > preview["items"][1]["score"]
    assert "You rated a book by this author highly" in preview["items"][0]["explanation"]


def test_digest_review_mints_personalized_run_and_replays_evidence(database):
    from afterword_engine.database import connect, rows
    from afterword_engine.decision_evidence import (
        load_decision_evidence,
        verify_decision_evidence_replay,
    )
    from afterword_engine.main import tracked_recommendations

    with transaction() as con:
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM candidate_quality")
        seeded_ids: list[int] = []
        for idx in range(1, 31):
            is_boosted_digest_pick = idx in {2, 30}
            cid = _seed_candidate(
                con,
                title=f"Digest Catalog {idx:02d}",
                author=(
                    "Beloved Digest Author"
                    if is_boosted_digest_pick
                    else f"Catalog Writer {idx:02d}"
                ),
                score=float(100 - idx),
                genres=(
                    ["Xenolinguistics", "Space Opera"]
                    if is_boosted_digest_pick
                    else ["Contemporary Fiction"]
                ),
            )
            seeded_ids.append(cid)
        # Seed mixed positive and negative interaction history so empirical-Bayes
        # personalization adjusts Digest Review scores relative to raw SQL scores.
        for hist_idx in range(1, 9):
            hist_id = _seed_candidate(
                con,
                title=f"Prior Favorite {hist_idx:02d}",
                author="Beloved Digest Author",
                score=82.0,
                genres=["Science Fiction", "Space Opera"],
                status="saved",
            )
            con.execute(
                "INSERT INTO recommendation_events("
                "event_key,candidate_id,event_type,source,occurred_at"
                ") VALUES(?,?,?,?,CURRENT_TIMESTAMP)",
                (f"seed-save:{hist_idx}", hist_id, "save", "ui"),
            )
        for rej_idx in range(1, 9):
            rej_id = _seed_candidate(
                con,
                title=f"Prior Reject {rej_idx:02d}",
                author=f"Disliked Writer {rej_idx:02d}",
                score=65.0,
                genres=["Mystery", "Thriller"],
                status="rejected",
            )
            con.execute(
                "INSERT INTO recommendation_events("
                "event_key,candidate_id,event_type,source,occurred_at"
                ") VALUES(?,?,?,?,CURRENT_TIMESTAMP)",
                (f"seed-reject:{rej_idx}", rej_id, "reject", "ui"),
            )
        already_shortlisted_id = seeded_ids[4]
        con.execute(
            "UPDATE candidates SET status='saved' WHERE id=?",
            (already_shortlisted_id,),
        )
        digest_pick_ids = [seeded_ids[1], already_shortlisted_id, seeded_ids[29]]
        con.execute(
            "INSERT INTO notification_deliveries("
            "id,period_key,channel,status,recipient,candidate_ids"
            ") VALUES(?,?,?,?,?,?)",
            (
                "delivery-2026-w39",
                "2026-W39",
                "discord",
                "sent",
                "webhook",
                json.dumps(digest_pick_ids),
            ),
        )
        con.execute(
            "INSERT INTO notification_deliveries("
            "id,period_key,channel,status,recipient,candidate_ids"
            ") VALUES(?,?,?,?,?,?)",
            (
                "delivery-2026-w40-resolved",
                "2026-W40",
                "discord",
                "sent",
                "webhook",
                json.dumps([already_shortlisted_id]),
            ),
        )

    expected_items, _ = tracked_recommendations(
        status="recommended",
        limit=len(digest_pick_ids),
        candidate_ids=digest_pick_ids,
        surface="digest_review",
        track=False,
    )
    expected_by_id = {item["id"]: item["score"] for item in expected_items}
    assert set(expected_by_id) == {seeded_ids[1], seeded_ids[29]}
    assert expected_by_id[seeded_ids[29]] != 70.0

    with TestClient(app, headers=authenticated_headers()) as client:
        # Pure preview requests stay strictly read-only (#394 coordination).
        preview_res = client.get("/api/digest/preview")
        assert preview_res.status_code == 200
        assert row("SELECT COUNT(*) count FROM recommendation_runs")["count"] == 0
        assert row("SELECT COUNT(*) count FROM recommendation_impressions")["count"] == 0

        for view_param in (None, "discover"):
            for flag_name in ("track_recommendations", "track_impressions"):
                overview_params: dict[str, object] = {
                    "recommendation_limit": 24,
                    "decision_limit": 24,
                    flag_name: "false",
                }
                if view_param is not None:
                    overview_params["view"] = view_param
                untracked = client.get("/api/overview", params=overview_params)
                assert untracked.status_code == 200
                untracked_payload = untracked.json()
                assert untracked_payload["recommendation_run_id"] == ""
                if view_param == "discover":
                    assert untracked_payload["hydrated"]["discover"] is False
                assert all(
                    item["recommendation_run_id"] == ""
                    for item in untracked_payload["recommendations"]
                )
                assert row("SELECT COUNT(*) count FROM recommendation_runs")["count"] == 0
                assert row("SELECT COUNT(*) count FROM recommendation_impressions")["count"] == 0

        # A resolved digest period with zero unread recommended books mints zero runs.
        resolved_review = client.get("/api/digest/review", params={"period": "2026-W40"})
        assert resolved_review.status_code == 200
        assert resolved_review.json() == {
            "period": "2026-W40",
            "ids": [already_shortlisted_id],
            "found": True,
            "recommendation_run_id": "",
            "items": [],
        }
        assert row("SELECT COUNT(*) count FROM recommendation_runs")["count"] == 0

        review_res = client.get("/api/digest/review", params={"period": "2026-W39"})
        assert review_res.status_code == 200
        review = review_res.json()
        run_id = review["recommendation_run_id"]
        assert review["found"] is True
        assert review["ids"] == digest_pick_ids
        assert isinstance(run_id, str) and len(run_id) >= 8
        assert [item["id"] for item in review["items"]] == [
            item["id"] for item in expected_items
        ]
        for item in review["items"]:
            assert item["status"] == "recommended"
            assert item["recommendation_run_id"] == run_id
            assert item["score"] == pytest.approx(expected_by_id[item["id"]])
            assert item["explanation"]

        runs = rows("SELECT id, metadata FROM recommendation_runs")
        assert len(runs) == 1
        assert runs[0]["id"] == run_id
        assert json.loads(runs[0]["metadata"])["surface"] == "digest_review"
        impressions = rows(
            "SELECT candidate_id FROM recommendation_impressions WHERE run_id=? ORDER BY rank",
            (run_id,),
        )
        assert [item["candidate_id"] for item in impressions] == [
            item["id"] for item in review["items"]
        ]

        with connect() as con:
            evidence = load_decision_evidence(con, run_id)
            assert evidence is not None
            assert evidence["decision"]["request_context"]["surface"] == "digest_review"
            replay = verify_decision_evidence_replay(evidence)
            assert replay["matches_archived"] is True

        token = client.post(
            "/api/settings/api-tokens", json={"name": "Automation Reader"}
        ).json()["token"]
        v1_overview = client.get(
            "/api/v1/overview",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert v1_overview.status_code == 200
        v1_payload = v1_overview.json()
        v1_run_id = v1_payload["recommendation_run_id"]
        assert isinstance(v1_run_id, str) and len(v1_run_id) >= 8
        assert any(
            item["status"] == "recommended" for item in v1_payload["recommendations"]
        )
        assert any(
            item["status"] == "saved" for item in v1_payload["recommendations"]
        )
        assert all(
            item["recommendation_run_id"]
            == (v1_run_id if item["status"] == "recommended" else "")
            for item in v1_payload["recommendations"]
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
