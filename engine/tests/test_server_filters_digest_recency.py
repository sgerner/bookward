import hashlib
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
                    ["Xenolinguistics", "Horror"]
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
        assert "group:Horror" in payload["recommendation_genres"]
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

        by_group = client.get(
            "/api/recommendations",
            params={"status": "recommended", "limit": 8, "genre": "group:Horror"},
        )
        assert by_group.status_code == 200
        assert [item["id"] for item in by_group.json()] == [deep_target_id]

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
    seen_background_flags: list[bool] = []

    def fake_rerank(reads, candidates, **kwargs):
        nonlocal rerank_calls
        rerank_calls += 1
        seen_background_flags.append(bool(kwargs.get("background_on_miss")))
        return list(candidates), {
            "applied": False,
            "reason": "cache_miss",
            "cached": False,
            "queued": True,
        }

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
        assert rerank_calls == 2
        assert seen_background_flags == [True, True]

        latest_filtered = row(
            "SELECT r.metadata, e.capture_status, e.reason, e.payload_bytes, e.vector_count "
            "FROM recommendation_run_evidence e "
            "JOIN recommendation_runs r ON r.id = e.run_id "
            "ORDER BY r.created_at DESC, r.rowid DESC LIMIT 1"
        )
        assert latest_filtered["capture_status"] == "incomplete"
        assert latest_filtered["reason"] == "filtered_query"
        assert latest_filtered["vector_count"] == 0
        assert latest_filtered["payload_bytes"] < latest_unfiltered["payload_bytes"]
        filtered_meta = json.loads(latest_filtered["metadata"])
        assert filtered_meta["interaction_learning"]["llm_rerank"] == {
            "applied": False,
            "reason": "cache_miss",
            "cached": False,
            "queued": True,
        }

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
            genres=["Solarpunk", "Mystery"],
        )
        undone_id = _seed_candidate(
            con,
            title="Temporary Pass Undone",
            author="Delta Writer",
            score=88.0,
            genres=["Horror"],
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
                json={"action": "maybe_later", "defer_until": "2199-01-01"},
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
            "group:Fantasy",
            "group:Mystery & thriller",
            "group:Science fiction",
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
            genres=["Cyber Noir", "Mystery"],
        )
        c2 = _seed_candidate(
            con,
            title="Noir Repeat Two",
            author="Noir Crowder",
            score=98.5,
            genres=["Cyber Noir", "Mystery"],
        )
        c3 = _seed_candidate(
            con,
            title="Noir Repeat Three",
            author="Noir Crowder",
            score=98.0,
            genres=["Cyber Noir", "Mystery"],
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
    assert pool_summary["recommendation_genres"] == [
        "group:Mystery & thriller",
        "group:Science fiction",
    ]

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
    # without promoting r2 (saturated "cd relay") into slot 7. Under discovery-slate-v4,
    # diversification continues onto page two and promotes tail_1 ahead of evicted repeats.
    assert full_ids[:8] == [m1, m2, r1, lead_1, lead_2, lead_3, tie_b, tie_a]
    assert full_ids[8:] == [tail_1, m3, r2]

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
            assert evidence["capture_status"] == "incomplete"
            assert evidence["reason"] == "digest_subset"

        token = client.post(
            "/api/settings/api-tokens", json={"name": "Automation Reader"}
        ).json()["token"]
        v1_overview = client.get(
            "/api/v1/overview",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert v1_overview.status_code == 200
        v1_payload = v1_overview.json()
        assert v1_payload["recommendation_run_id"] == ""
        assert any(
            item["status"] == "recommended" for item in v1_payload["recommendations"]
        )
        assert any(
            item["status"] == "saved" for item in v1_payload["recommendations"]
        )
        assert all(
            item["recommendation_run_id"] == ""
            for item in v1_payload["recommendations"]
            if item["status"] == "recommended"
        )
        assert len(rows("SELECT id FROM recommendation_runs")) == 1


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
                # Only the last row, far beyond the page, is true crime; rows
                # hidden from the archive carry genres that must not appear.
                genres=[{1: "Horror", 2: "Humor", 3: "Romance", 28: "True crime"}.get(idx, "Fantasy")],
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
        assert payload["decision_genres"] == ["group:Fantasy", "group:True crime"]


def test_overview_decision_archive_preloads_enabled_cover_urls_without_per_row_connections(
    database, monkeypatch
):
    from afterword_engine import database as db_module, main as main_module

    def _seed_decisions(start_idx: int, end_idx: int) -> None:
        with transaction() as con:
            for idx in range(start_idx, end_idx + 1):
                candidate_id = _seed_candidate(
                    con,
                    title=f"Cover Archive {idx:02d}",
                    author=f"Cover Author {idx:02d}",
                    score=float(100 - idx),
                    genres=[f"Cover Genre {idx:02d}"],
                    status="rejected",
                )
                if idx % 2 == 0:
                    con.execute(
                        "UPDATE candidates SET cover_url='' WHERE id=?",
                        (candidate_id,),
                    )
                con.execute(
                    "INSERT INTO feedback(candidate_id,action) VALUES(?,'reject')",
                    (candidate_id,),
                )

    with transaction() as con:
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM candidate_quality")
        con.execute("DELETE FROM reads")
        con.execute("DELETE FROM read_metadata")

    orig_connect = db_module.connect

    def _measure_overview_and_verify(client: TestClient, expected_count: int) -> dict[str, int]:
        rec_response = client.get(
            "/api/recommendations",
            params={"status": "decisions", "limit": 24},
        )
        assert rec_response.status_code == 200
        expected_decisions = [
            (item["id"], item["cover_url"]) for item in rec_response.json()
        ]
        assert len(expected_decisions) == expected_count

        connect_counts: dict[str, int] = {}
        for mode, params in (
            ("decisions", {"view": "decisions", "decision_limit": 24}),
            ("full", {"decision_limit": 24}),
        ):
            count = 0

            def _counting_connect():
                nonlocal count
                count += 1
                return orig_connect()

            monkeypatch.setattr(db_module, "connect", _counting_connect)
            monkeypatch.setattr(main_module, "connect", _counting_connect)
            try:
                response = client.get("/api/overview", params=params)
            finally:
                monkeypatch.setattr(db_module, "connect", orig_connect)
                monkeypatch.setattr(main_module, "connect", orig_connect)

            assert response.status_code == 200
            decisions = response.json()["decisions"]
            assert [(item["id"], item["cover_url"]) for item in decisions] == expected_decisions
            assert all("_enabled_cover_urls" not in item for item in decisions)
            connect_counts[mode] = count
        return connect_counts

    with TestClient(app, headers=authenticated_headers()) as client:
        _seed_decisions(1, 10)
        counts_at_10 = _measure_overview_and_verify(client, 10)

        _seed_decisions(11, 24)
        counts_at_24 = _measure_overview_and_verify(client, 24)

    assert counts_at_10["decisions"] == counts_at_24["decisions"]
    assert counts_at_10["full"] == counts_at_24["full"]


def test_digest_review_preserves_delivery_order_without_variety_notes_and_isolates_discover_seed(
    database, monkeypatch
):
    from afterword_engine.config import settings
    from afterword_engine.database import connect, rows
    from afterword_engine.decision_evidence import (
        load_decision_evidence,
    )

    monkeypatch.setattr(settings, "exploration_enabled", True)
    monkeypatch.setattr(settings, "exploration_epsilon", 0.25)
    monkeypatch.setattr(settings, "exploration_stable_top_k", 2)

    with transaction() as con:
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM candidate_quality")
        pool_ids: list[int] = []
        # Create 20 candidates; three share "Prolific Digest Author" so Discover would swap #3 for variety.
        for idx in range(1, 21):
            is_prolific = idx in {1, 2, 3}
            cid = _seed_candidate(
                con,
                title=f"Digest Sequence {idx:02d}",
                author="Prolific Digest Author" if is_prolific else f"Distinct Writer {idx:02d}",
                score=float(100 - idx),
                genres=[f"Genre {idx:02d}"],
            )
            pool_ids.append(cid)

        # Delivery intentionally orders lower-scored pick FIRST and includes all 3 same-author picks.
        reverse_delivery_ids = [pool_ids[9], pool_ids[2], pool_ids[1], pool_ids[0]]
        con.execute(
            "INSERT INTO notification_deliveries("
            "id,period_key,channel,status,recipient,candidate_ids"
            ") VALUES(?,?,?,?,?,?)",
            (
                "delivery-2026-w41",
                "2026-W41",
                "discord",
                "sent",
                "webhook",
                json.dumps(reverse_delivery_ids),
            ),
        )

    with TestClient(app, headers=authenticated_headers()) as client:
        # 1. Establish a Discover session exploration seed on page 1.
        page1_res = client.get(
            "/api/recommendations",
            params={"status": "recommended", "limit": 8, "offset": 0},
        )
        assert page1_res.status_code == 200
        discover_run_1 = page1_res.json()[0]["recommendation_run_id"]
        assert discover_run_1
        discover_meta_1 = json.loads(
            row("SELECT metadata FROM recommendation_runs WHERE id=?", (discover_run_1,))[
                "metadata"
            ]
        )
        discover_seed = discover_meta_1["exploration_seed"]
        assert discover_seed == discover_run_1

        # 2. Open Digest Review in the same authenticated browser session.
        review_res = client.get("/api/digest/review", params={"period": "2026-W41"})
        assert review_res.status_code == 200
        review = review_res.json()
        digest_run_id = review["recommendation_run_id"]
        assert digest_run_id and digest_run_id != discover_run_1

        # Rendered items strictly preserve delivery_order without "Moved up for variety" notes.
        assert [item["id"] for item in review["items"]] == reverse_delivery_ids
        for item in review["items"]:
            assert not any(
                "Moved up for variety" in line for line in item["explanation"]
            )

        # recommendation_impressions ranks 1..N match rendered delivery_order.
        impressions = rows(
            "SELECT candidate_id, rank, propensity FROM recommendation_impressions "
            "WHERE run_id=? ORDER BY rank",
            (digest_run_id,),
        )
        assert [(imp["candidate_id"], imp["rank"]) for imp in impressions] == [
            (cid, idx) for idx, cid in enumerate(reverse_delivery_ids, start=1)
        ]
        assert all(imp["propensity"] == 1.0 for imp in impressions)

        with connect() as con:
            evidence = load_decision_evidence(con, digest_run_id)
            assert evidence is not None
            assert evidence["capture_status"] == "incomplete"
            assert evidence["reason"] == "digest_subset"

        # 3. Return to Discover page 2: window fallback keeps discover_seed, and explicit
        # seed_run_id=digest_run_id never supplies a Discover seed.
        page2_window = client.get(
            "/api/recommendations",
            params={"status": "recommended", "limit": 8, "offset": 8},
        )
        assert page2_window.status_code == 200
        discover_run_2 = page2_window.json()[0]["recommendation_run_id"]
        discover_meta_2 = json.loads(
            row("SELECT metadata FROM recommendation_runs WHERE id=?", (discover_run_2,))[
                "metadata"
            ]
        )
        assert discover_meta_2["exploration_seed"] == discover_seed

        page2_forged = client.get(
            "/api/recommendations",
            params={
                "status": "recommended",
                "limit": 8,
                "offset": 8,
                "seed_run_id": digest_run_id,
            },
        )
        assert page2_forged.status_code == 200
        forged_run = page2_forged.json()[0]["recommendation_run_id"]
        forged_meta = json.loads(
            row("SELECT metadata FROM recommendation_runs WHERE id=?", (forged_run,))[
                "metadata"
            ]
        )
        assert forged_meta["exploration_seed"] != digest_run_id

        # 4. Exposure attribution remains active when acting on a Digest Review card.
        act_res = client.post(
            f"/api/recommendations/{reverse_delivery_ids[0]}/feedback",
            json={
                "action": "save",
                "run_id": digest_run_id,
            },
        )
        assert act_res.status_code == 200
        outcomes = rows(
            "SELECT i.run_id, i.candidate_id, o.label, o.label_kind "
            "FROM recommendation_outcomes o "
            "JOIN recommendation_impressions i ON i.id = o.impression_id "
            "WHERE i.run_id=? AND i.candidate_id=?",
            (digest_run_id, reverse_delivery_ids[0]),
        )
        assert len(outcomes) == 1
        assert outcomes[0]["label"] == 1.0
        assert outcomes[0]["label_kind"] == "explicit_feedback"
        evidence_outcomes = rows(
            "SELECT run_id, candidate_id, label, label_kind FROM recommendation_evidence_outcomes "
            "WHERE run_id=? AND candidate_id=?",
            (digest_run_id, reverse_delivery_ids[0]),
        )
        assert len(evidence_outcomes) == 1
        assert evidence_outcomes[0]["label"] == 1.0
        assert evidence_outcomes[0]["label_kind"] == "explicit_feedback"



def test_select_digest_reason_skips_negative_llm_deltas_and_nudges():
    from afterword_engine.digest import _select_digest_reason

    with_positive = {
        "explanation": [
            "Reduced: LLM delta (-1.20): Older classic canon",
            "Reduced: LLM rerank (-0.90): Lower fit",
            "Closest highly rated title: Piranesi",
            "From Speculative Feed",
        ],
        "source_name": "Speculative Feed",
    }
    assert _select_digest_reason(with_positive) == "Closest highly rated title: Piranesi"

    only_caveats_and_source = {
        "explanation": [
            "Reduced: LLM delta (-1.20): Older classic canon",
            "LLM delta (-0.75): Legacy negative reason",
            "Reduced: LLM rerank (-1.10): Lower fit",
            "Moved up for variety so one author does not crowd your top picks",
            "From Speculative Feed",
        ],
        "source_name": "Speculative Feed",
    }
    assert _select_digest_reason(only_caveats_and_source) == "From Speculative Feed"

    positive_llm_wins = {
        "explanation": [
            "Reduced: LLM delta (-1.20): Older classic canon",
            "LLM delta (+1.05): Matches recent space opera favorites",
            "From Speculative Feed",
        ],
        "source_name": "Speculative Feed",
    }
    assert (
        _select_digest_reason(positive_llm_wins)
        == "LLM delta (+1.05): Matches recent space opera favorites"
    )


def test_recommendations_exclude_genre_filters_consistently_and_preserves_order(database):
    with transaction() as con:
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM candidate_quality")
        _seed_candidate(
            con,
            title="Haunted Manor",
            author="Author A",
            score=95.0,
            genres=["Horror", "Fantasy"],
        )
        _seed_candidate(
            con,
            title="Starlight Kingdom",
            author="Author B",
            score=90.0,
            genres=["Fantasy", "Romance"],
        )
        _seed_candidate(
            con,
            title="Citadel of Ash",
            author="Author C",
            score=85.0,
            genres=["Fantasy", "Adventure"],
        )
        _seed_candidate(
            con,
            title="Quiet Archipelago",
            author="Author D",
            score=80.0,
            genres=["Fantasy", "Speculative Fiction"],
        )
        _seed_candidate(
            con,
            title="Saved Teen Quest",
            author="Author E",
            score=88.0,
            genres=["Fantasy", "Young Adult"],
            status="saved",
        )
        _seed_candidate(
            con,
            title="Saved Adult Quest",
            author="Author F",
            score=82.0,
            genres=["Fantasy", "Literary Fiction"],
            status="saved",
        )

    headers = authenticated_headers()
    with TestClient(app, headers=headers) as client:
        # Single genre exclusion (case-insensitive) preserves ranking order and accurate has_more.
        page1 = client.get(
            "/api/recommendations",
            params=[
                ("status", "recommended"),
                ("limit", "2"),
                ("offset", "0"),
                ("exclude_genre", "horror"),
                ("exclude_genre", "   "),
            ],
        )
        assert page1.status_code == 200
        assert [item["title"] for item in page1.json()] == [
            "Starlight Kingdom",
            "Citadel of Ash",
        ]
        assert page1.headers.get("X-Bookward-Has-More") == "true"

        page2 = client.get(
            "/api/recommendations",
            params=[
                ("status", "recommended"),
                ("limit", "2"),
                ("offset", "2"),
                ("exclude_genre", "Horror"),
            ],
        )
        assert page2.status_code == 200
        assert [item["title"] for item in page2.json()] == ["Quiet Archipelago"]
        assert page2.headers.get("X-Bookward-Has-More") == "false"

        # Multi-genre exclusion on /api/recommendations.
        multi = client.get(
            "/api/recommendations",
            params=[
                ("status", "recommended"),
                ("exclude_genre", "Horror"),
                ("exclude_genre", "Romance"),
            ],
        )
        assert multi.status_code == 200
        assert [item["title"] for item in multi.json()] == [
            "Citadel of Ash",
            "Quiet Archipelago",
        ]

        # /api/v1/recommendations combining positive genre with exclude_genre.
        token_resp = client.post(
            "/api/settings/api-tokens",
            json={"name": "exclude-genre-test", "scope": "read"},
        )
        assert token_resp.status_code == 200
        v1_headers = {"Authorization": f"Bearer {token_resp.json()['token']}"}
        v1_resp = client.get(
            "/api/v1/recommendations",
            params=[
                ("status", "recommended"),
                ("genre", "Fantasy"),
                ("exclude_genre", "Romance"),
                ("exclude_genre", "Horror"),
            ],
            headers=v1_headers,
        )
        assert v1_resp.status_code == 200
        assert [item["title"] for item in v1_resp.json()] == [
            "Citadel of Ash",
            "Quiet Archipelago",
        ]

        # Shortlist (status=saved) exclusion filtering.
        shortlist = client.get(
            "/api/recommendations",
            params=[
                ("status", "saved"),
                ("genre", "Fantasy"),
                ("exclude_genre", "Young Adult"),
            ],
        )
        assert shortlist.status_code == 200
        assert [item["title"] for item in shortlist.json()] == ["Saved Adult Quest"]

        # Validation bounds: > 20 items or > 100 chars return HTTP 400.
        too_many = client.get(
            "/api/recommendations",
            params=[("status", "recommended")]
            + [("exclude_genre", f"Genre {i}") for i in range(21)],
        )
        assert too_many.status_code == 400

        too_long = client.get(
            "/api/recommendations",
            params=[
                ("status", "recommended"),
                ("exclude_genre", "x" * 101),
            ],
        )
        assert too_long.status_code == 400

