import json
from pathlib import Path

import pytest
from fastapi import Response
from fastapi.testclient import TestClient

from auth_helpers import authenticated_headers
from afterword_engine import profiles
from afterword_engine.config import settings
from afterword_engine.database import initialize, normalize_key, row, transaction
from afterword_engine.main import api_recommendations, app, recommendations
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
    source_url: str | None = None,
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
            source_url or f"https://openlibrary.org/works/OL{abs(hash(key)) % 900000 + 100000}W",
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


def test_genre_filter_runs_diversification_after_filtering_without_stale_global_swaps(
    database,
):
    with transaction() as con:
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM candidate_quality")
        # Seed 3 high-scoring Space Opera books by one author so an unfiltered global pass
        # would swap "High Fantasy Gem" (93.5) ahead of "Global Repeat 3" (94.0) with a variety note.
        _seed_candidate(
            con,
            title="Higher Fantasy Leader",
            author="Fantasy Leader Author",
            score=96.0,
            genres=["Fantasy"],
        )
        _seed_candidate(
            con,
            title="Global Repeat 1",
            author="Global Repeat Author",
            score=95.0,
            genres=["Space Opera"],
        )
        _seed_candidate(
            con,
            title="Global Repeat 2",
            author="Global Repeat Author",
            score=94.5,
            genres=["Space Opera"],
        )
        _seed_candidate(
            con,
            title="Global Repeat 3",
            author="Global Repeat Author",
            score=94.0,
            genres=["Space Opera"],
        )
        _seed_candidate(
            con,
            title="High Fantasy Gem",
            author="Distinct Fantasy Author",
            score=93.5,
            genres=["Fantasy"],
        )
        _seed_candidate(
            con,
            title="Lower Fantasy Tail",
            author="Third Fantasy Author",
            score=82.0,
            genres=["Fantasy"],
        )

        # Seed a Cyberpunk subset where 3 books share one author and a distinct author sits within
        # MAX_DISPLACEMENT=3 and MAX_SCORE_SACRIFICE=5.0 so filtered diversification swaps it in.
        _seed_candidate(
            con,
            title="Cyber Repeat 1",
            author="Cyber Prolific",
            score=91.0,
            genres=["Cyberpunk"],
        )
        _seed_candidate(
            con,
            title="Cyber Repeat 2",
            author="Cyber Prolific",
            score=90.5,
            genres=["Cyberpunk"],
        )
        _seed_candidate(
            con,
            title="Cyber Repeat 3",
            author="Cyber Prolific",
            score=90.0,
            genres=["Cyberpunk"],
        )
        _seed_candidate(
            con,
            title="Cyber Diverse Pick",
            author="Distinct Cyber Author",
            score=88.5,
            genres=["Cyberpunk"],
        )

    with TestClient(app, headers=authenticated_headers()) as client:
        # Unfiltered Discover swaps High Fantasy Gem ahead of Global Repeat 3 and attaches variety note.
        unfiltered = client.get(
            "/api/recommendations", params={"status": "recommended", "limit": 8}
        )
        assert unfiltered.status_code == 200
        unfiltered_by_title = {item["title"]: item for item in unfiltered.json()}
        assert any(
            "Moved up for variety so one author does not crowd your top picks" in note
            for note in unfiltered_by_title["High Fantasy Gem"]["explanation"]
        )

        # Filtering by Fantasy ranks strictly by score and omits variety notes when no filtered swap occurs.
        fantasy_res = client.get(
            "/api/recommendations",
            params={"status": "recommended", "genre": "Fantasy", "limit": 8},
        )
        assert fantasy_res.status_code == 200
        assert fantasy_res.headers.get("x-bookward-has-more") == "false"
        fantasy_items = fantasy_res.json()
        assert [item["title"] for item in fantasy_items] == [
            "Higher Fantasy Leader",
            "High Fantasy Gem",
            "Lower Fantasy Tail",
        ]
        for item in fantasy_items:
            assert all(
                "Moved up for variety" not in note
                for note in item["explanation"]
            )

        # Filtering by Cyberpunk runs bounded diversification on the filtered slate and attaches variety note.
        cyber_res = client.get(
            "/api/recommendations",
            params={"status": "recommended", "genre": "Cyberpunk", "limit": 8},
        )
        assert cyber_res.status_code == 200
        assert cyber_res.headers.get("x-bookward-has-more") == "false"
        cyber_items = cyber_res.json()
        assert [item["title"] for item in cyber_items] == [
            "Cyber Repeat 1",
            "Cyber Repeat 2",
            "Cyber Diverse Pick",
            "Cyber Repeat 3",
        ]
        assert sum(1 for item in cyber_items[:3] if item["author"] == "Cyber Prolific") == 2
        assert any(
            "Moved up for variety so one author does not crowd your top picks" in note
            for note in cyber_items[2]["explanation"]
        )


def test_recommendations_header_pagination_and_offset_impression_ranks_across_private_and_v1_endpoints(
    database,
):
    from afterword_engine.database import rows
    from afterword_engine.evaluation import ips_ndcg_at_k, ips_precision_at_k, load_rows

    with transaction() as con:
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM candidate_quality")
        for idx in range(1, 36):
            _seed_candidate(
                con,
                title=f"Discover Slate {idx:02d}",
                author=f"Distinct Author {idx:02d}",
                score=float(100 - idx * 0.5),
                genres=["Science Fiction"],
                status="recommended",
                source_url=f"https://openlibrary.org/works/OL810{idx:03d}W",
            )
        _seed_candidate(
            con,
            title="Shortlisted Entry",
            author="Saved Author",
            score=91.0,
            genres=["Fantasy"],
            status="saved",
            source_url="https://openlibrary.org/works/OL810901W",
        )
        _seed_candidate(
            con,
            title="Imported Entry",
            author="Imported Author",
            score=90.0,
            genres=["Fantasy"],
            status="imported",
            source_url="https://openlibrary.org/works/OL810902W",
        )

    headers = authenticated_headers()
    with TestClient(app, headers=headers) as client:
        # Page 1 (offset=0, limit=8): exact 8 items, X-Bookward-Has-More: true, 8 impressions ranked 1..8.
        page_one = client.get(
            "/api/recommendations",
            params={"status": "recommended", "limit": 8, "offset": 0},
        )
        assert page_one.status_code == 200
        assert page_one.headers.get("x-bookward-has-more") == "true"
        page_one_items = page_one.json()
        assert isinstance(page_one_items, list)
        assert len(page_one_items) == 8
        run_page_one = page_one.headers.get("x-bookward-recommendation-run")
        assert run_page_one
        assert all(item["recommendation_run_id"] == run_page_one for item in page_one_items)

        p1_impressions = rows(
            "SELECT candidate_id, rank FROM recommendation_impressions WHERE run_id=? ORDER BY rank",
            (run_page_one,),
        )
        assert len(p1_impressions) == 8
        assert [imp["rank"] for imp in p1_impressions] == list(range(1, 9))

        # Page 4 (offset=24, limit=8): exact 8 items, X-Bookward-Has-More: true, 8 impressions ranked 25..32.
        page_four = client.get(
            "/api/recommendations",
            params={"status": "recommended", "limit": 8, "offset": 24},
        )
        assert page_four.status_code == 200
        assert page_four.headers.get("x-bookward-has-more") == "true"
        page_four_items = page_four.json()
        assert len(page_four_items) == 8
        run_page_four = page_four.headers.get("x-bookward-recommendation-run")
        assert run_page_four and run_page_four != run_page_one

        p4_impressions = rows(
            "SELECT candidate_id, rank FROM recommendation_impressions WHERE run_id=? ORDER BY rank",
            (run_page_four,),
        )
        assert len(p4_impressions) == 8
        assert [imp["rank"] for imp in p4_impressions] == list(range(25, 33))
        p4_archived = rows(
            "SELECT candidate_id, rank FROM recommendation_evidence_exposures WHERE run_id=? ORDER BY rank",
            (run_page_four,),
        )
        assert [exp["rank"] for exp in p4_archived] == list(range(25, 33))

        # Verify evaluation.py computes positive IPS metrics at k=32 (and None/0 at k=8) for rank 26!
        rank_26_candidate_id = int(page_four_items[1]["id"])
        fb_res = client.post(
            f"/api/recommendations/{rank_26_candidate_id}/feedback",
            json={"action": "save", "run_id": run_page_four},
        )
        assert fb_res.status_code == 200
        p4_eval_rows = [
            item for item in load_rows(database) if item["run_id"] == run_page_four
        ]
        assert ips_precision_at_k(p4_eval_rows, 8) is None
        assert (ips_precision_at_k(p4_eval_rows, 32) or 0.0) > 0.0
        assert (ips_ndcg_at_k(p4_eval_rows, 32) or 0.0) > 0.0

        # Terminal page (offset=32, limit=8): remaining 2 items (35 seeded - 1 saved above = 34), X-Bookward-Has-More: false.
        last_page = client.get(
            "/api/recommendations",
            params={"status": "recommended", "limit": 8, "offset": 32},
        )
        assert last_page.status_code == 200
        assert last_page.headers.get("x-bookward-has-more") == "false"
        assert len(last_page.json()) == 2

        # Non-discovery status ("saved") logs zero runs/impressions and omits run IDs.
        runs_before_saved = row("SELECT COUNT(*) count FROM recommendation_runs")["count"]
        saved_res = client.get(
            "/api/recommendations",
            params={"status": "saved", "limit": 8, "offset": 0},
        )
        assert saved_res.status_code == 200
        assert saved_res.headers.get("x-bookward-has-more") == "false"
        assert saved_res.headers.get("x-bookward-recommendation-run") is None
        saved_items = saved_res.json()
        assert len(saved_items) == 3
        assert all(item["recommendation_run_id"] == "" for item in saved_items)
        assert row("SELECT COUNT(*) count FROM recommendation_runs")["count"] == runs_before_saved

        # Public /api/v1/recommendations preserves JSON array contract + X-Bookward-Has-More header.
        tok_res = client.post("/api/settings/api-tokens", json={"name": "pagination-spec"})
        assert tok_res.status_code == 200
        api_token = tok_res.json()["token"]

    with TestClient(app, headers={"Authorization": f"Bearer {api_token}"}) as v1_client:
        v1_p1 = v1_client.get(
            "/api/v1/recommendations",
            params={"status": "recommended", "limit": 8, "offset": 0},
        )
        assert v1_p1.status_code == 200
        assert v1_p1.headers.get("x-bookward-has-more") == "true"
        assert v1_p1.headers.get("x-bookward-recommendation-run")
        v1_items = v1_p1.json()
        assert isinstance(v1_items, list)
        assert len(v1_items) == 8

        runs_before_v1_saved = row("SELECT COUNT(*) count FROM recommendation_runs")["count"]
        v1_saved = v1_client.get(
            "/api/v1/recommendations",
            params={"status": "saved", "limit": 8, "offset": 0},
        )
        assert v1_saved.status_code == 200
        assert v1_saved.headers.get("x-bookward-has-more") == "false"
        assert v1_saved.headers.get("x-bookward-recommendation-run") is None
        assert v1_saved.json()[0]["recommendation_run_id"] == ""
        assert row("SELECT COUNT(*) count FROM recommendation_runs")["count"] == runs_before_v1_saved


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


def test_post_rerank_filtering_is_decoupled_from_pagination_and_transport():
    from fastapi import Response
    import afterword_engine.main as main_module

    raw_pool = [
        {
            "id": 1,
            "title": "Nebula Archive",
            "author": "Writer One",
            "status": "recommended",
            "score": 92.0,
            "genres": ["Space Opera", "Mystery"],
            "explanation": ["Base"],
            "cover_url": "",
            "source_url": "https://example.com/1",
        },
        {
            "id": 2,
            "title": "Harbor Cipher",
            "author": "Writer Two",
            "status": "recommended",
            "score": 90.0,
            "genres": ["Mystery"],
            "explanation": ["Base"],
            "cover_url": "",
            "source_url": "https://example.com/2",
        },
        {
            "id": 3,
            "title": "Lantern Protocol",
            "author": "Writer Three",
            "status": "recommended",
            "score": 88.0,
            "genres": ["Mystery"],
            "explanation": ["Base"],
            "cover_url": "",
            "source_url": "https://example.com/3",
        },
        {
            "id": 4,
            "title": "Saved Mystery",
            "author": "Writer Four",
            "status": "saved",
            "score": 85.0,
            "genres": ["Mystery"],
            "explanation": ["Base"],
            "cover_url": "",
            "source_url": "https://example.com/4",
        },
        {
            "id": 5,
            "title": "New Mystery",
            "author": "Writer Five",
            "status": "new",
            "score": 81.0,
            "genres": ["Mystery"],
            "explanation": ["Base"],
            "cover_url": "",
            "source_url": "https://example.com/5",
        },
    ]

    pool_summary: dict[str, object] = {}
    filtered_stage = main_module._rank_and_filter_discovery_pool(
        raw_pool,
        status=None,
        is_filtered=True,
        search=None,
        genre="Mystery",
        cached_vectors={},
        learning_metadata={"mode": "confidence_gated_live", "applied": False},
        exploration_scope="legacy:sess-stage",
        exploration_seed="run-seed-stage",
        pool_summary=pool_summary,
    )
    # Pool summary captures full pre-filter discovery counts/genres while filtering happens before pagination.
    assert pool_summary == {
        "recommended_total": 3,
        "recommendation_genres": ["Mystery", "Space Opera"],
    }
    assert [item["id"] for item in filtered_stage["recommended"]] == [1, 2, 3]
    assert [item["id"] for item in filtered_stage["non_recommended"]] == [4, 5]
    assert all("recommendation_run_id" not in item for item in filtered_stage["recommended"])

    # Stage 2 (_paginate_discovery_pool) slices exact pages without touching run persistence or HTTP headers.
    p1_items, p1_disc, p1_more, p1_off, p1_lim = main_module._paginate_discovery_pool(
        recommended=filtered_stage["recommended"],
        non_recommended=filtered_stage["non_recommended"],
        status=None,
        limit=2,
        offset=0,
        recommended_limit=None,
    )
    assert [item["id"] for item in p1_items] == [1, 2]
    assert [item["id"] for item in p1_disc] == [1, 2]
    assert (p1_more, p1_off, p1_lim) == (True, 0, 2)

    p2_items, p2_disc, p2_more, p2_off, _ = main_module._paginate_discovery_pool(
        recommended=filtered_stage["recommended"],
        non_recommended=filtered_stage["non_recommended"],
        status=None,
        limit=2,
        offset=2,
        recommended_limit=None,
    )
    assert [(item["id"], item["status"]) for item in p2_items] == [
        (3, "recommended"),
        (4, "saved"),
    ]
    assert [item["id"] for item in p2_disc] == [3]
    assert (p2_more, p2_off) == (True, 2)

    p3_items, p3_disc, p3_more, p3_off, _ = main_module._paginate_discovery_pool(
        recommended=filtered_stage["recommended"],
        non_recommended=filtered_stage["non_recommended"],
        status=None,
        limit=2,
        offset=4,
        recommended_limit=None,
    )
    assert [(item["id"], item["status"]) for item in p3_items] == [(5, "new")]
    assert p3_disc == []
    assert (p3_more, p3_off) == (False, 4)

    # Exact-limit terminal page on recommended pool (3 items, offset=1, limit=2 -> has_more=False).
    exact_items, exact_disc, exact_more, exact_off, _ = main_module._paginate_discovery_pool(
        recommended=filtered_stage["recommended"],
        non_recommended=[],
        status="recommended",
        limit=2,
        offset=1,
        recommended_limit=None,
    )
    assert [item["id"] for item in exact_items] == [2, 3]
    assert [item["id"] for item in exact_disc] == [2, 3]
    assert (exact_more, exact_off) == (False, 1)

    # Stage 3 (_persist_discovery_page_run) skips persistence when zero discovery exposures, track_impressions=False, or boundary invalid.
    from datetime import UTC, datetime

    assert (
        main_module._persist_discovery_page_run(
            p3_disc,
            ranking_at=datetime.now(UTC),
        )
        == ""
    )
    assert (
        main_module._persist_discovery_page_run(
            p1_disc,
            track_impressions=False,
            ranking_at=datetime.now(UTC),
        )
        == ""
    )
    assert (
        main_module._persist_discovery_page_run(
            p1_disc,
            completion_boundary_valid=False,
            ranking_at=datetime.now(UTC),
        )
        == ""
    )

    # Stage 4 (_attach_recommendations_transport) attaches headers & per-item run IDs strictly for discovery exposures.
    mixed_resp = Response()
    mixed_payload = main_module._attach_recommendations_transport(
        mixed_resp,
        p2_items,
        run_id="run-stage-mixed",
        has_more=p2_more,
    )
    assert mixed_resp.headers["X-Bookward-Has-More"] == "true"
    assert mixed_resp.headers["X-Bookward-Recommendation-Run"] == "run-stage-mixed"
    assert [(item["id"], item["recommendation_run_id"]) for item in mixed_payload] == [
        (3, "run-stage-mixed"),
        (4, ""),
    ]

    tail_resp = Response()
    tail_payload = main_module._attach_recommendations_transport(
        tail_resp,
        p3_items,
        run_id="run-should-not-leak",
        has_more=p3_more,
    )
    assert tail_resp.headers["X-Bookward-Has-More"] == "false"
    assert tail_resp.headers.get("X-Bookward-Recommendation-Run") is None
    assert [(item["id"], item["recommendation_run_id"]) for item in tail_payload] == [
        (5, ""),
    ]


def test_mixed_and_exact_limit_terminal_pages_preserve_exposure_contract(database):
    from afterword_engine.database import row, rows

    with transaction() as con:
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM candidate_quality")
        con.execute("DELETE FROM recommendation_runs")
        con.execute("DELETE FROM recommendation_impressions")
        con.execute("DELETE FROM recommendation_evidence_exposures")
        rec_ids = [
            _seed_candidate(
                con,
                title=f"Mixed Rec {idx}",
                author=f"Mixed Author {idx}",
                score=float(96 - idx),
                genres=["Literary Fiction"],
            )
            for idx in range(1, 5)
        ]
        saved_id = _seed_candidate(
            con,
            title="Mixed Saved",
            author="Saved Writer",
            score=75.0,
            genres=["Literary Fiction"],
        )
        imported_id = _seed_candidate(
            con,
            title="Mixed Imported",
            author="Imported Writer",
            score=74.0,
            genres=["Literary Fiction"],
        )
        new_id = _seed_candidate(
            con,
            title="Mixed New",
            author="New Writer",
            score=73.0,
            genres=["Literary Fiction"],
        )
        con.execute("UPDATE candidates SET status='saved' WHERE id=?", (saved_id,))
        con.execute("UPDATE candidates SET status='imported' WHERE id=?", (imported_id,))
        con.execute("UPDATE candidates SET status='new' WHERE id=?", (new_id,))

    with TestClient(app, headers=authenticated_headers()) as client:
        # 1. Exact-limit terminal page on status=recommended (4 items total, limit=2 -> page 2 has 2 items and has_more=false).
        rec_p1 = client.get(
            "/api/recommendations",
            params={"status": "recommended", "limit": 2, "offset": 0},
        )
        assert rec_p1.status_code == 200
        assert rec_p1.headers.get("x-bookward-has-more") == "true"
        run_rec_p1 = rec_p1.headers.get("x-bookward-recommendation-run")
        assert run_rec_p1

        rec_p2 = client.get(
            "/api/recommendations",
            params={
                "status": "recommended",
                "limit": 2,
                "offset": 2,
                "seed_run_id": run_rec_p1,
            },
        )
        assert rec_p2.status_code == 200
        assert rec_p2.headers.get("x-bookward-has-more") == "false"
        run_rec_p2 = rec_p2.headers.get("x-bookward-recommendation-run")
        assert run_rec_p2 and run_rec_p2 != run_rec_p1
        assert len(rec_p2.json()) == 2
        assert [
            r["rank"]
            for r in rows(
                "SELECT rank FROM recommendation_impressions WHERE run_id=? ORDER BY rank",
                (run_rec_p2,),
            )
        ] == [3, 4]
        assert [
            r["rank"]
            for r in rows(
                "SELECT rank FROM recommendation_evidence_exposures WHERE run_id=? ORDER BY rank",
                (run_rec_p2,),
            )
        ] == [3, 4]

        # 2. Mixed page (status=all, offset=2, limit=3): contains 2 recommended + 1 non-recommended.
        mixed_mid = client.get(
            "/api/recommendations",
            params={"status": "all", "limit": 3, "offset": 2, "seed_run_id": run_rec_p1},
        )
        assert mixed_mid.status_code == 200
        assert mixed_mid.headers.get("x-bookward-has-more") == "true"
        run_mixed = mixed_mid.headers.get("x-bookward-recommendation-run")
        assert run_mixed
        mixed_items = mixed_mid.json()
        assert len(mixed_items) == 3
        rec_on_mixed = [item for item in mixed_items if item["status"] == "recommended"]
        non_rec_on_mixed = [item for item in mixed_items if item["status"] != "recommended"]
        assert len(rec_on_mixed) == 2
        assert len(non_rec_on_mixed) == 1
        assert all(item["recommendation_run_id"] == run_mixed for item in rec_on_mixed)
        assert all(item["recommendation_run_id"] == "" for item in non_rec_on_mixed)
        assert [
            (r["candidate_id"], r["rank"])
            for r in rows(
                "SELECT candidate_id, rank FROM recommendation_impressions WHERE run_id=? ORDER BY rank",
                (run_mixed,),
            )
        ] == [(rec_on_mixed[0]["id"], 3), (rec_on_mixed[1]["id"], 4)]
        assert [
            (r["candidate_id"], r["rank"])
            for r in rows(
                "SELECT candidate_id, rank FROM recommendation_evidence_exposures WHERE run_id=? ORDER BY rank",
                (run_mixed,),
            )
        ] == [(rec_on_mixed[0]["id"], 3), (rec_on_mixed[1]["id"], 4)]

        # 3. Exact-limit mixed terminal page with ZERO recommended items (offset=5, limit=2 on 7-item pool):
        #    X-Bookward-Has-More is false, X-Bookward-Recommendation-Run is omitted, and zero runs are created.
        runs_before_tail = row("SELECT COUNT(*) count FROM recommendation_runs")["count"]
        mixed_tail = client.get(
            "/api/recommendations",
            params={"status": "all", "limit": 2, "offset": 5, "seed_run_id": run_mixed},
        )
        assert mixed_tail.status_code == 200
        assert mixed_tail.headers.get("x-bookward-has-more") == "false"
        assert mixed_tail.headers.get("x-bookward-recommendation-run") is None
        tail_items = mixed_tail.json()
        assert len(tail_items) == 2
        assert all(item["status"] != "recommended" for item in tail_items)
        assert all(item["recommendation_run_id"] == "" for item in tail_items)
        assert row("SELECT COUNT(*) count FROM recommendation_runs")["count"] == runs_before_tail
        assert set(rec_ids) == {
            item["id"] for item in (rec_p1.json() + rec_p2.json())
        }
