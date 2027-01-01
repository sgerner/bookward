"""Regression tests for view-scoped /api/overview loads and non-Discover guardrails."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import HTTPException
from fastapi.testclient import TestClient
import pytest

from auth_helpers import authenticated_headers
import afterword_engine.database as engine_database
from afterword_engine import llm_reranker, main as main_module, profiles, secrets
from afterword_engine.config import settings
from afterword_engine.database import (
    connect,
    initialize,
    normalize_key,
    transaction,
    upsert_settings,
)
from afterword_engine.main import app


def _seed_candidate(
    con,
    *,
    title: str,
    author: str,
    score: float,
    source_id: int,
    status: str = "recommended",
    genres: list[str] | None = None,
) -> int:
    cid = con.execute(
        "INSERT INTO candidates(title,author,description,genres,score,status,source_id,normalized_key) "
        "VALUES(?,?,?,?,?,?,?,?)",
        (
            title,
            author,
            f"Synopsis for {title}",
            json.dumps(genres or ["Science Fiction"]),
            score,
            status,
            source_id,
            normalize_key(title, author),
        ),
    ).lastrowid
    con.execute(
        "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.9,"
        "metadata_confidence=0.9 WHERE candidate_id=?",
        (cid,),
    )
    return int(cid)


def _table_counts() -> dict[str, int]:
    with connect() as con:
        return {
            table: int(con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
            for table in (
                "recommendation_runs",
                "recommendation_impressions",
                "recommendation_evidence_exposures",
                "recommendation_run_evidence",
            )
        }


def _seed_workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    monkeypatch.setattr(settings, "db", str(tmp_path / "scoped_overview.db"))
    monkeypatch.setattr(settings, "backup_dir", str(tmp_path / "backups"))
    initialize()
    profiles.initialize_auth()

    with transaction() as con:
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM reads")
        default_source_id = int(
            con.execute("SELECT id FROM sources WHERE is_default=1 LIMIT 1").fetchone()[0]
        )
        rec_1 = _seed_candidate(
            con,
            title="Discover Pick Alpha",
            author="Author Alpha",
            score=95.0,
            source_id=default_source_id,
            status="recommended",
            genres=["Science Fiction", "Space Opera"],
        )
        rec_2 = _seed_candidate(
            con,
            title="Discover Pick Beta",
            author="Author Beta",
            score=89.0,
            source_id=default_source_id,
            status="recommended",
            genres=["Fantasy"],
        )
        saved_id = _seed_candidate(
            con,
            title="Saved Book One",
            author="Saved Author",
            score=91.0,
            source_id=default_source_id,
            status="saved",
            genres=["Mystery"],
        )
        imported_id = _seed_candidate(
            con,
            title="Imported Book Two",
            author="Imported Author",
            score=88.0,
            source_id=default_source_id,
            status="imported",
            genres=["History"],
        )
        deferred_id = _seed_candidate(
            con,
            title="Deferred Book",
            author="Deferred Author",
            score=82.0,
            source_id=default_source_id,
            status="maybe_later",
            genres=["Literary Fiction"],
        )
        con.execute(
            "INSERT INTO feedback(candidate_id,action) VALUES(?,'maybe_later')",
            (deferred_id,),
        )
        rejected_1 = _seed_candidate(
            con,
            title="Rejected Book One",
            author="Rejected Author One",
            score=76.0,
            source_id=default_source_id,
            status="rejected",
            genres=["Thriller"],
        )
        con.execute(
            "INSERT INTO feedback(candidate_id,action) VALUES(?,'reject')",
            (rejected_1,),
        )
        rejected_2 = _seed_candidate(
            con,
            title="Rejected Book Two",
            author="Rejected Author Two",
            score=71.0,
            source_id=default_source_id,
            status="rejected",
            genres=["Biography"],
        )
        con.execute(
            "INSERT INTO feedback(candidate_id,action) VALUES(?,'reject')",
            (rejected_2,),
        )
        for index in range(15):
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) "
                "VALUES(?,?,?,?,?)",
                (
                    f"Read Book {index:02d}",
                    f"Reader Author {index:02d}",
                    5 if index % 2 == 0 else 4,
                    f"2026-01-{index + 1:02d}",
                    "goodreads_csv",
                ),
            )
        upsert_settings(
            {
                "llm_rerank_enabled": "1",
                "llm_rerank_provider": "openai",
                "llm_rerank_api_url": "https://api.openai.com/v1/chat/completions",
                "llm_rerank_api_key": "sk-test-rerank-key",
                "llm_rerank_model": "gpt-4o-mini",
            },
            connection=con,
        )

    return {
        "recommended_ids": [rec_1, rec_2],
        "saved_id": saved_id,
        "imported_id": imported_id,
        "decision_ids": [deferred_id, rejected_1, rejected_2],
    }


@pytest.mark.parametrize(
    ("params", "expected_hydrated"),
    [
        (
            {"view": "sources"},
            {"discover": False, "saved": False, "decisions": False, "history": False},
        ),
        (
            {"view": "settings"},
            {"discover": False, "saved": False, "decisions": False, "history": True},
        ),
        (
            {"view": "saved"},
            {"discover": False, "saved": True, "decisions": False, "history": False},
        ),
        (
            {"view": "decisions", "decision_limit": 2},
            {"discover": False, "saved": False, "decisions": True, "history": False},
        ),
        (
            {"view": "decisions", "filter": "read"},
            {"discover": False, "saved": False, "decisions": False, "history": False},
        ),
    ],
)
def test_non_discover_views_skip_runs_llm_write_transactions_and_reuse_one_connection(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    params: dict[str, Any],
    expected_hydrated: dict[str, bool],
) -> None:
    seeded = _seed_workspace(tmp_path, monkeypatch)
    headers = authenticated_headers()

    llm_calls: list[Any] = []

    def fail_llm(*args, **kwargs):
        llm_calls.append((args, kwargs))
        raise AssertionError("Non-Discover overview loads must never call LLM reranking")

    monkeypatch.setattr(main_module, "rerank_with_llm_sync", fail_llm)
    monkeypatch.setattr(llm_reranker, "rerank_with_llm_sync", fail_llm)

    connections = []
    statements: list[str] = []
    original_connect = main_module.connect
    write_transactions = 0
    original_transaction = engine_database.transaction

    def tracking_connect():
        con = original_connect()
        con.set_trace_callback(statements.append)
        connections.append(con)
        return con

    def tracking_transaction(*args, **kwargs):
        nonlocal write_transactions
        write_transactions += 1
        return original_transaction(*args, **kwargs)

    monkeypatch.setattr(main_module, "connect", tracking_connect)
    monkeypatch.setattr(main_module, "transaction", tracking_transaction)
    monkeypatch.setattr(engine_database, "transaction", tracking_transaction)

    with TestClient(app, headers=headers) as client:
        connections.clear()
        statements.clear()
        write_transactions = 0
        response = client.get("/api/overview", params=params)

    assert response.status_code == 200
    payload = response.json()
    assert llm_calls == []
    assert len(connections) == 1
    assert write_transactions == 0
    assert not any(
        stmt.lstrip().upper().startswith(("BEGIN IMMEDIATE", "INSERT ", "UPDATE ", "DELETE "))
        for stmt in statements
    )
    assert _table_counts() == {
        "recommendation_runs": 0,
        "recommendation_impressions": 0,
        "recommendation_evidence_exposures": 0,
        "recommendation_run_evidence": 0,
    }

    assert payload["hydrated"] == expected_hydrated
    assert payload["recommendation_run_id"] == ""
    assert payload["counts"]["reads"] == 15
    assert payload["counts"]["shortlist_candidates"] == 2
    assert payload["counts"]["sources"] >= 1
    assert len(payload["sources"]) >= 1
    assert payload["settings"]["llm_rerank"]["enabled"] is True

    view = params["view"]
    if view == "saved":
        assert [item["id"] for item in payload["recommendations"]] == [
            seeded["saved_id"],
            seeded["imported_id"],
        ]
        assert {item["status"] for item in payload["recommendations"]} == {
            "saved",
            "imported",
        }
        assert all(item["recommendation_run_id"] == "" for item in payload["recommendations"])
        assert payload["decisions"] == []
        assert payload["history"] == []
    elif view == "decisions" and params.get("filter") != "read":
        assert payload["recommendations"] == []
        assert len(payload["decisions"]) == 2
        assert payload["decisions_has_more"] is True
        assert set(payload["decision_genres"]) == {
            "group:Biography & memoir",
            "group:Literary fiction",
            "group:Mystery & thriller",
        }
        assert payload["history"] == []
    elif view == "decisions" and params.get("filter") == "read":
        assert payload["recommendations"] == []
        assert payload["decisions"] == []
        assert payload["decisions_has_more"] is False
        assert payload["decision_genres"] == []
        assert payload["history"] == []
    elif view == "settings":
        assert payload["recommendations"] == []
        assert payload["decisions"] == []
        assert len(payload["history"]) == 12
    elif view == "sources":
        assert payload["recommendations"] == []
        assert payload["decisions"] == []
        assert payload["history"] == []


def test_discover_view_and_parameterless_overview_preserve_contracts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = _seed_workspace(tmp_path, monkeypatch)
    headers = authenticated_headers()
    llm_calls = 0

    def fake_rerank(read_rows, recommended, **kwargs):
        nonlocal llm_calls
        llm_calls += 1
        return list(reversed(recommended)), {"applied": True, "reason": "ok"}

    monkeypatch.setattr(main_module, "rerank_with_llm_sync", fake_rerank)

    with TestClient(app, headers=headers) as client:
        discover_res = client.get(
            "/api/overview",
            params={"view": "discover", "recommendation_limit": 1},
        )
        assert discover_res.status_code == 200
        discover = discover_res.json()
        assert llm_calls == 1
        assert discover["hydrated"] == {
            "discover": True,
            "saved": False,
            "decisions": False,
            "history": False,
        }
        assert len(discover["recommendation_run_id"]) >= 8
        assert len(discover["recommendations"]) == 1
        assert discover["recommendations"][0]["status"] == "recommended"
        assert discover["recommendations_has_more"] is True
        assert set(discover["recommendation_genres"]) == {
            "group:Fantasy",
            "group:Science fiction",
        }
        assert discover["decisions"] == []
        assert discover["history"] == []
        assert discover["counts"]["shortlist_candidates"] == 2
        assert _table_counts()["recommendation_runs"] == 1

        # Parameterless GET /api/overview keeps the full legacy contract.
        legacy_res = client.get("/api/overview", params={"recommendation_limit": 1})
        assert legacy_res.status_code == 200
        legacy = legacy_res.json()
        assert "hydrated" not in legacy
        assert {item["status"] for item in legacy["recommendations"]} == {
            "recommended",
            "saved",
            "imported",
        }
        assert len(legacy["decisions"]) == 3
        assert len(legacy["history"]) == 12
        assert "api_tokens" in legacy["settings"]

        # Create API token and verify public /api/v1/overview keeps full contract without api_tokens.
        token_res = client.post("/api/settings/api-tokens", json={"name": "cli"})
        assert token_res.status_code == 200
        token = token_res.json()["token"]
        v1_res = client.get(
            "/api/v1/overview",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert v1_res.status_code == 200
        v1 = v1_res.json()
        assert "hydrated" not in v1
        assert "api_tokens" not in v1["settings"]
        assert len(v1["decisions"]) == 3
        assert len(v1["history"]) == 12
        assert {item["id"] for item in v1["recommendations"]} >= {
            seeded["saved_id"],
            seeded["imported_id"],
        }


def _seed_non_llm_secrets_and_tokens() -> None:
    with transaction() as con:
        upsert_settings(
            {
                "nyt_api_key": "nyt-secret-key",
                "librarr_api_key": "librarr-secret-key",
                "embedding_api_key": "embedding-secret-key",
                "association_google_books_api_key": "google-books-secret-key",
                "association_librarything_api_key": "librarything-secret-key",
                "digest_discord_webhook_url": "https://discord.example/webhook/secret",
                "digest_smtp_username": "smtp-secret-user",
                "digest_smtp_password": "smtp-secret-password",
            },
            connection=con,
        )
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES('goodreads_rss_url',?,0) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value,secret=0",
            (secrets.seal("https://www.goodreads.com/review/list_rss/123?key=rss-secret"),),
        )
        con.execute(
            "INSERT INTO sources(name,url,kind,enabled,is_default) VALUES(?,?,?,?,0)",
            ("Custom Sci-Fi Feed", "https://feeds.example/scifi.xml", "web", 1),
        )
    profiles.create_profile_api_token("legacy", "slice-token")


def test_slice_only_requires_valid_view_parameter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed_workspace(tmp_path, monkeypatch)
    headers = authenticated_headers()

    with pytest.raises(HTTPException) as missing_view_exc:
        main_module.overview_payload(slice_only=True)
    assert missing_view_exc.value.status_code == 400

    with pytest.raises(HTTPException) as invalid_view_exc:
        main_module.overview_payload(view="unknown", slice_only=True)  # type: ignore[arg-type]
    assert invalid_view_exc.value.status_code == 400

    with TestClient(app, headers=headers) as client:
        res = client.get("/api/overview", params={"slice_only": "true"})
        assert res.status_code == 400


@pytest.mark.parametrize(
    ("params", "expected_hydrated"),
    [
        (
            {"view": "sources"},
            {"discover": False, "saved": False, "decisions": False, "history": False},
        ),
        (
            {"view": "settings"},
            {"discover": False, "saved": False, "decisions": False, "history": True},
        ),
        (
            {"view": "saved"},
            {"discover": False, "saved": True, "decisions": False, "history": False},
        ),
        (
            {"view": "decisions", "decision_limit": 2},
            {"discover": False, "saved": False, "decisions": True, "history": False},
        ),
        (
            {"view": "decisions", "filter": "read"},
            {"discover": False, "saved": False, "decisions": False, "history": False},
        ),
    ],
)
def test_non_discover_slice_only_omits_sources_settings_and_skips_auth_connect_and_unseal(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    params: dict[str, Any],
    expected_hydrated: dict[str, bool],
) -> None:
    _seed_workspace(tmp_path, monkeypatch)
    _seed_non_llm_secrets_and_tokens()
    headers = authenticated_headers()

    with TestClient(app, headers=headers) as client:
        full_response = client.get("/api/overview", params=params)
    assert full_response.status_code == 200
    full_payload = full_response.json()
    assert "sources" in full_payload
    assert "settings" in full_payload
    assert "sources" in full_payload["counts"]
    assert "recommended_candidates" in full_payload["counts"]

    unseal_calls: list[str] = []
    original_unseal = secrets.unseal

    def fail_unseal(value: str) -> str:
        unseal_calls.append(value)
        raise AssertionError("Non-Discover slice_only overview must never call unseal")

    def fail_safe_settings(*args, **kwargs):
        raise AssertionError("slice_only overview must never call safe_settings")

    def fail_list_tokens(*args, **kwargs):
        raise AssertionError("slice_only overview must never list API tokens")

    monkeypatch.setattr(secrets, "unseal", fail_unseal)
    monkeypatch.setattr(main_module, "safe_settings", fail_safe_settings)
    monkeypatch.setattr(profiles, "list_profile_api_tokens", fail_list_tokens)

    # Direct overview_payload(slice_only=True) must never open auth.sqlite3 via auth_connect.
    original_auth_connect = profiles.auth_connect
    auth_connect_calls = 0

    def fail_auth_connect(*args, **kwargs):
        nonlocal auth_connect_calls
        auth_connect_calls += 1
        raise AssertionError("overview_payload(slice_only=True) must never call auth_connect")

    monkeypatch.setattr(profiles, "auth_connect", fail_auth_connect)
    direct_payload = main_module.overview_payload(
        view=params["view"],
        filter=params.get("filter"),
        decision_limit=params.get("decision_limit", 24),
        slice_only=True,
    )
    assert auth_connect_calls == 0
    assert unseal_calls == []
    assert "sources" not in direct_payload
    assert "settings" not in direct_payload

    # Route-level GET /api/overview?...&slice_only=true: track SQL statements and auth_connect.
    def counting_auth_connect(*args, **kwargs):
        nonlocal auth_connect_calls
        auth_connect_calls += 1
        return original_auth_connect(*args, **kwargs)

    monkeypatch.setattr(profiles, "auth_connect", counting_auth_connect)
    connections = []
    statements: list[str] = []
    original_connect = main_module.connect

    def tracking_connect():
        con = original_connect()
        con.set_trace_callback(statements.append)
        connections.append(con)
        return con

    monkeypatch.setattr(main_module, "connect", tracking_connect)

    with TestClient(app, headers=headers) as client:
        auth_connect_calls = 0
        connections.clear()
        statements.clear()
        slice_response = client.get(
            "/api/overview",
            params={**params, "slice_only": "true"},
        )

    assert slice_response.status_code == 200
    payload = slice_response.json()
    assert unseal_calls == []
    assert len(connections) == 1
    # Middleware resolves the session once; overview_payload itself opens zero auth connections.
    assert auth_connect_calls == 1
    settings_statements = [stmt for stmt in statements if "FROM settings" in stmt]
    if params["view"] == "saved":
        # Shortlist slices read only personal mute-rule keys to populate
        # matched_personal_labels while still skipping full settings/secrets loads.
        allowed_saved_settings = {
            f"SELECT value FROM settings WHERE key='{key}'"
            for key in ("muted_authors", "muted_series", "muted_genres")
        }
        assert set(settings_statements) <= allowed_saved_settings
    else:
        assert settings_statements == []
    assert not any("SELECT * FROM sources" in stmt for stmt in statements)
    assert not any("SELECT COUNT(*) count FROM sources" in stmt for stmt in statements)
    assert not any("notification_deliveries" in stmt for stmt in statements)

    assert "sources" not in payload
    assert "settings" not in payload
    assert "sources" not in payload["counts"]
    assert "recommended_candidates" not in payload["counts"]
    assert payload["hydrated"] == expected_hydrated
    for preserved_key in (
        "preparation",
        "jobs",
        "recommendations",
        "recommendations_has_more",
        "recommendation_genres",
        "decisions",
        "decisions_has_more",
        "decision_genres",
        "recommendation_run_id",
        "history",
        "hydrated",
    ):
        assert payload[preserved_key] == full_payload[preserved_key]
    for count_key in (
        "reads",
        "candidates",
        "accepted_candidates",
        "decision_candidates",
        "shortlist_candidates",
    ):
        assert payload["counts"][count_key] == full_payload["counts"][count_key]
    assert original_unseal is not None


def test_discover_slice_only_decodes_only_llm_rerank_secret_and_skips_auth_connect(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed_workspace(tmp_path, monkeypatch)
    _seed_non_llm_secrets_and_tokens()
    headers = authenticated_headers()

    llm_calls: list[dict[str, Any]] = []

    def fake_rerank(read_rows, recommended, **kwargs):
        llm_calls.append(kwargs)
        return list(reversed(recommended)), {"applied": True, "reason": "ok"}

    monkeypatch.setattr(main_module, "rerank_with_llm_sync", fake_rerank)

    decrypted_plaintexts: list[str] = []
    original_unseal = secrets.unseal

    def tracking_unseal(value: str) -> str:
        plaintext = original_unseal(value)
        decrypted_plaintexts.append(plaintext)
        return plaintext

    def fail_list_tokens(*args, **kwargs):
        raise AssertionError("discover slice_only overview must never list API tokens")

    monkeypatch.setattr(secrets, "unseal", tracking_unseal)
    monkeypatch.setattr(profiles, "list_profile_api_tokens", fail_list_tokens)

    # Direct overview_payload(view='discover', slice_only=True) must never call auth_connect.
    original_auth_connect = profiles.auth_connect
    auth_connect_calls = 0

    def fail_auth_connect(*args, **kwargs):
        nonlocal auth_connect_calls
        auth_connect_calls += 1
        raise AssertionError("overview_payload(view='discover', slice_only=True) must never call auth_connect")

    monkeypatch.setattr(profiles, "auth_connect", fail_auth_connect)
    direct_discover = main_module.overview_payload(
        view="discover",
        recommendation_limit=1,
        slice_only=True,
    )
    assert auth_connect_calls == 0
    assert "sources" not in direct_discover
    assert "settings" not in direct_discover
    assert "sources" not in direct_discover["counts"]
    assert "recommended_candidates" not in direct_discover["counts"]
    assert len(llm_calls) == 1
    assert llm_calls[0]["api_key"] == "sk-test-rerank-key"
    assert decrypted_plaintexts == ["sk-test-rerank-key"]

    # Route-level GET /api/overview?view=discover&slice_only=true
    def counting_auth_connect(*args, **kwargs):
        nonlocal auth_connect_calls
        auth_connect_calls += 1
        return original_auth_connect(*args, **kwargs)

    monkeypatch.setattr(profiles, "auth_connect", counting_auth_connect)
    decrypted_plaintexts.clear()
    llm_calls.clear()

    with TestClient(app, headers=headers) as client:
        auth_connect_calls = 0
        res = client.get(
            "/api/overview",
            params={
                "view": "discover",
                "recommendation_limit": 1,
                "slice_only": "true",
            },
        )

    assert res.status_code == 200
    discover = res.json()
    assert auth_connect_calls == 1
    assert len(llm_calls) == 1
    assert llm_calls[0]["api_key"] == "sk-test-rerank-key"
    assert decrypted_plaintexts == ["sk-test-rerank-key"]
    assert "sources" not in discover
    assert "settings" not in discover
    assert "sources" not in discover["counts"]
    assert "recommended_candidates" not in discover["counts"]
    assert discover["hydrated"] == {
        "discover": True,
        "saved": False,
        "decisions": False,
        "history": False,
    }
    assert len(discover["recommendation_run_id"]) >= 8
    assert len(discover["recommendations"]) == 1
    assert discover["recommendations"][0]["status"] == "recommended"
    assert discover["recommendations_has_more"] is True


def test_discover_overview_exclude_genre_filters_books_impressions_and_keeps_full_genres(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    seeded = _seed_workspace(tmp_path, monkeypatch)
    rec_1, _rec_2 = seeded["recommended_ids"]
    upsert_settings({"llm_rerank_enabled": "0"})
    headers = authenticated_headers()

    with TestClient(app, headers=headers) as client:
        res = client.get(
            "/api/overview",
            params=[
                ("view", "discover"),
                ("exclude_genre", "Fantasy"),
                ("track_impressions", "true"),
            ],
        )

    assert res.status_code == 200
    payload = res.json()
    assert [item["id"] for item in payload["recommendations"]] == [rec_1]
    assert set(payload["recommendation_genres"]) == {
        "group:Fantasy",
        "group:Science fiction",
    }
    assert len(payload["recommendation_run_id"]) >= 8
    assert payload["hydrated"]["discover"] is True

    with connect() as con:
        impressed_ids = [
            int(row[0])
            for row in con.execute(
                "SELECT candidate_id FROM recommendation_impressions ORDER BY candidate_id"
            ).fetchall()
        ]
    assert impressed_ids == [rec_1]


def test_discover_overview_exclude_genre_empty_result_and_validation_and_non_discover_views(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    seeded = _seed_workspace(tmp_path, monkeypatch)
    _rec_1, rec_2 = seeded["recommended_ids"]
    upsert_settings({"llm_rerank_enabled": "0"})
    headers = authenticated_headers()

    with TestClient(app, headers=headers) as client:
        empty_res = client.get(
            "/api/overview",
            params=[
                ("view", "discover"),
                ("exclude_genre", "Fantasy"),
                ("exclude_genre", "Science Fiction"),
                ("track_impressions", "true"),
            ],
        )
        assert empty_res.status_code == 200
        empty_payload = empty_res.json()
        assert empty_payload["recommendations"] == []
        assert empty_payload["recommendations_has_more"] is False
        assert set(empty_payload["recommendation_genres"]) == {
            "group:Fantasy",
            "group:Science fiction",
        }
        assert _table_counts()["recommendation_impressions"] == 0

        too_many_res = client.get(
            "/api/overview",
            params=[("view", "discover")]
            + [
                ("exclude_genre", f"Genre-{idx}")
                for idx in range(main_module.MAX_EXCLUDE_GENRES + 1)
            ],
        )
        assert too_many_res.status_code == 400

        too_long_res = client.get(
            "/api/overview",
            params=[
                ("view", "discover"),
                ("exclude_genre", "x" * (main_module.MAX_EXCLUDE_GENRE_LENGTH + 1)),
            ],
        )
        assert too_long_res.status_code == 400

        saved_res = client.get(
            "/api/overview",
            params=[
                ("view", "saved"),
                ("exclude_genre", "Mystery"),
            ],
        )
        assert saved_res.status_code == 200
        saved_ids = {item["id"] for item in saved_res.json()["recommendations"]}
        assert seeded["saved_id"] in saved_ids

        unscoped_res = client.get(
            "/api/overview",
            params=[
                ("exclude_genre", "Fantasy"),
                ("track_impressions", "false"),
            ],
        )
        assert unscoped_res.status_code == 200
        unscoped_ids = {item["id"] for item in unscoped_res.json()["recommendations"]}
        assert rec_2 in unscoped_ids


def test_sources_overview_opt_in_recommendation_genres_is_lightweight_and_filtered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed_workspace(tmp_path, monkeypatch)
    headers = authenticated_headers()

    with transaction() as con:
        enabled_source_id = int(
            con.execute(
                "INSERT INTO sources(name,url,kind,enabled,is_default) "
                "VALUES('Active Feed','https://example.org/active.xml','rss',1,0)"
            ).lastrowid
        )
        disabled_source_id = int(
            con.execute(
                "INSERT INTO sources(name,url,kind,enabled,is_default) "
                "VALUES('Paused Feed','https://example.org/paused.xml','rss',0,0)"
            ).lastrowid
        )
        _seed_candidate(
            con,
            title="Paused Source Pick",
            author="Paused Author",
            score=96.0,
            source_id=disabled_source_id,
            status="recommended",
            genres=["Disabled Source Genre"],
        )
        quarantined_id = _seed_candidate(
            con,
            title="Quarantined Pick",
            author="Quarantined Author",
            score=94.0,
            source_id=enabled_source_id,
            status="recommended",
            genres=["Quarantined Genre"],
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='quarantine' WHERE candidate_id=?",
            (quarantined_id,),
        )

    llm_calls: list[Any] = []

    def fail_llm(*args, **kwargs):
        llm_calls.append((args, kwargs))
        raise AssertionError("view=sources overview must never call LLM reranking")

    monkeypatch.setattr(main_module, "rerank_with_llm_sync", fail_llm)
    monkeypatch.setattr(llm_reranker, "rerank_with_llm_sync", fail_llm)

    connections = []
    original_connect = main_module.connect
    write_transactions = 0
    original_transaction = engine_database.transaction

    def tracking_connect():
        con = original_connect()
        connections.append(con)
        return con

    def tracking_transaction(*args, **kwargs):
        nonlocal write_transactions
        write_transactions += 1
        return original_transaction(*args, **kwargs)

    monkeypatch.setattr(main_module, "connect", tracking_connect)
    monkeypatch.setattr(engine_database, "transaction", tracking_transaction)
    monkeypatch.setattr(main_module, "transaction", tracking_transaction)

    before_counts = _table_counts()
    with TestClient(app, headers=headers) as client:
        connections.clear()
        write_transactions = 0
        opt_in_res = client.get(
            "/api/overview",
            params={
                "view": "sources",
                "track_impressions": "false",
                "include_recommendation_genres": "true",
            },
        )
        default_res = client.get(
            "/api/overview",
            params={
                "view": "sources",
                "track_impressions": "false",
            },
        )

    assert opt_in_res.status_code == 200
    opt_in_payload = opt_in_res.json()
    assert opt_in_payload["recommendations"] == []
    assert opt_in_payload["recommendations_has_more"] is False
    assert opt_in_payload["recommendation_run_id"] == ""
    assert opt_in_payload["hydrated"] == {
        "discover": False,
        "saved": False,
        "decisions": False,
        "history": False,
    }
    assert opt_in_payload["recommendation_genres"] == [
        "group:Fantasy",
        "group:Science fiction",
    ]

    assert default_res.status_code == 200
    assert default_res.json()["recommendation_genres"] == []

    assert llm_calls == []
    assert write_transactions == 0
    assert len(connections) == 2  # One connection per /api/overview request
    assert _table_counts() == before_counts


def test_sources_overview_opt_in_recommendation_genres_matches_discover_parity_and_skips_enrichments(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed_workspace(tmp_path, monkeypatch)
    headers = authenticated_headers()

    with transaction() as con:
        enabled_source_id = int(
            con.execute(
                "INSERT INTO sources(name,url,kind,enabled,is_default) "
                "VALUES('Secondary Active Feed','https://example.org/secondary.xml','rss',1,0)"
            ).lastrowid
        )
        disabled_source_id = int(
            con.execute(
                "INSERT INTO sources(name,url,kind,enabled,is_default) "
                "VALUES('Primary Paused Feed','https://example.org/paused-primary.xml','rss',0,0)"
            ).lastrowid
        )

        # 1. Eligible multi-source candidate: primary source disabled, secondary source enabled.
        multi_source_id = _seed_candidate(
            con,
            title="Multi Source Gem",
            author="Multi Source Author",
            score=93.0,
            source_id=disabled_source_id,
            status="recommended",
            genres=["Young Adult"],
        )
        con.execute(
            "INSERT INTO candidate_sources(candidate_id,source_id,source_url) VALUES(?,?,?)",
            (multi_source_id, enabled_source_id, "https://example.org/secondary/multi-source-gem"),
        )

        # 2. Read overlap -> suppressed.
        con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source) VALUES(?,?,?,?,?)",
            (
                "Already Read Novel",
                "Read Overlap Author",
                5,
                "2026-01-20",
                "goodreads_csv",
            ),
        )
        _seed_candidate(
            con,
            title="Already Read Novel",
            author="Read Overlap Author",
            score=92.0,
            source_id=enabled_source_id,
            status="recommended",
            genres=["Horror"],
        )

        # 3. Shortlist overlap -> suppressed (matches "Saved Book One" / "Saved Author").
        _seed_candidate(
            con,
            title="Saved Book One: A Novel",
            author="Saved Author",
            score=91.5,
            source_id=enabled_source_id,
            status="recommended",
            genres=["Romance"],
        )

        # 4. Active decision overlap -> suppressed (matches "Rejected Book One" / "Rejected Author One").
        _seed_candidate(
            con,
            title="Rejected Book One: A Novel",
            author="Rejected Author One",
            score=90.5,
            source_id=enabled_source_id,
            status="recommended",
            genres=["Humor"],
        )

        # 5. Suppressed shelf overlap -> suppressed.
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf,title,author) VALUES('currently-reading',?,?)",
            ("Currently Reading Epic", "Shelf Author"),
        )
        _seed_candidate(
            con,
            title="Currently Reading Epic",
            author="Shelf Author",
            score=90.0,
            source_id=enabled_source_id,
            status="recommended",
            genres=["True crime"],
        )

        # 6. Muted author -> suppressed.
        _seed_candidate(
            con,
            title="Muted Author Work",
            author="Blocked Writer",
            score=89.5,
            source_id=enabled_source_id,
            status="recommended",
            genres=["Travel"],
        )

        # 7. Muted series -> suppressed.
        _seed_candidate(
            con,
            title="The Shadow Tower (Shadow Cycle, #2)",
            author="Series Writer",
            score=89.0,
            source_id=enabled_source_id,
            status="recommended",
            genres=["Short stories"],
        )

        # 8. Muted genre -> suppressed.
        _seed_candidate(
            con,
            title="Muted Genre Book",
            author="Genre Writer",
            score=88.5,
            source_id=enabled_source_id,
            status="recommended",
            genres=["Banned Cozy", "Cooking"],
        )

        # 9. Hide-mode content warning -> suppressed.
        cw_cid = _seed_candidate(
            con,
            title="Hidden Warning Book",
            author="Warning Writer",
            score=88.0,
            source_id=enabled_source_id,
            status="recommended",
            genres=["LGBT"],
        )
        con.execute(
            "UPDATE candidates SET content_warnings=? WHERE id=?",
            (json.dumps(["graphic violence"]), cw_cid),
        )

        upsert_settings(
            {
                "llm_rerank_enabled": "0",
                "muted_authors": json.dumps([{"key": "blocked writer", "name": "Blocked Writer"}]),
                "muted_series": json.dumps([{"key": "shadow cycle", "name": "Shadow Cycle"}]),
                "muted_genres": json.dumps([{"key": "banned cozy", "name": "Banned Cozy"}]),
                "content_warning_terms": json.dumps(
                    [{"key": "graphic violence", "name": "Graphic Violence"}]
                ),
                "content_warning_mode": "hide",
            },
            connection=con,
        )

    llm_calls: list[Any] = []
    enrichment_calls: list[str] = []

    def fail_llm(*args, **kwargs):
        llm_calls.append((args, kwargs))
        raise AssertionError("view=sources overview must never call LLM reranking")

    def track_pub_years(*args, **kwargs):
        enrichment_calls.append("attach_publication_years")
        return original_attach_publication_years(*args, **kwargs)

    def track_loans(*args, **kwargs):
        enrichment_calls.append("fetch_active_loans_by_candidate_ids")
        return original_fetch_active_loans(*args, **kwargs)

    def track_awards(*args, **kwargs):
        enrichment_calls.append("fetch_awards_by_candidate_ids")
        return original_fetch_awards(*args, **kwargs)

    original_attach_publication_years = main_module.attach_publication_years
    original_fetch_active_loans = main_module.fetch_active_loans_by_candidate_ids
    original_fetch_awards = main_module.fetch_awards_by_candidate_ids

    monkeypatch.setattr(main_module, "rerank_with_llm_sync", fail_llm)
    monkeypatch.setattr(llm_reranker, "rerank_with_llm_sync", fail_llm)

    connections = []
    original_connect = main_module.connect
    write_transactions = 0
    original_transaction = engine_database.transaction

    def tracking_connect():
        con = original_connect()
        connections.append(con)
        return con

    def tracking_transaction(*args, **kwargs):
        nonlocal write_transactions
        write_transactions += 1
        return original_transaction(*args, **kwargs)

    monkeypatch.setattr(main_module, "connect", tracking_connect)
    monkeypatch.setattr(engine_database, "transaction", tracking_transaction)
    monkeypatch.setattr(main_module, "transaction", tracking_transaction)

    before_counts = _table_counts()
    with TestClient(app, headers=headers) as client:
        discover_res = client.get(
            "/api/overview",
            params={
                "view": "discover",
                "track_impressions": "false",
            },
        )
        assert discover_res.status_code == 200
        discover_genres = discover_res.json()["recommendation_genres"]

        # Track enrichments, connections, and writes strictly on the view=sources requests.
        monkeypatch.setattr(main_module, "attach_publication_years", track_pub_years)
        monkeypatch.setattr(
            main_module, "fetch_active_loans_by_candidate_ids", track_loans
        )
        monkeypatch.setattr(main_module, "fetch_awards_by_candidate_ids", track_awards)
        connections.clear()
        write_transactions = 0
        enrichment_calls.clear()

        opt_in_res = client.get(
            "/api/overview",
            params={
                "view": "sources",
                "track_impressions": "false",
                "include_recommendation_genres": "true",
            },
        )
        default_res = client.get(
            "/api/overview",
            params={
                "view": "sources",
                "track_impressions": "false",
            },
        )

    assert opt_in_res.status_code == 200
    opt_in_genres = opt_in_res.json()["recommendation_genres"]
    assert opt_in_genres == discover_genres
    assert opt_in_genres == [
        "group:Fantasy",
        "group:Science fiction",
        "group:Young adult",
    ]
    assert default_res.status_code == 200
    assert default_res.json()["recommendation_genres"] == []

    assert enrichment_calls == []
    assert llm_calls == []
    assert write_transactions == 0
    assert len(connections) == 2  # One connection per /api/overview request
    assert _table_counts() == before_counts


def test_sources_overview_opt_in_recommendation_genres_preserves_duplicate_work_feedback_tie_break(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed_workspace(tmp_path, monkeypatch)
    headers = authenticated_headers()

    with transaction() as con:
        default_source_id = int(
            con.execute("SELECT id FROM sources WHERE is_default=1 LIMIT 1").fetchone()[0]
        )
        # Seed two editions of the same work with equal status and score, different genres,
        # and opposing candidate ID vs latest feedback ID order:
        # - lower_id has newer feedback -> must win in both Discover and genre-only overview
        # - higher_id has older feedback -> must be deduplicated away in both paths
        lower_id = _seed_candidate(
            con,
            title="Tie Break Novel",
            author="Tie Break Author",
            score=94.0,
            source_id=default_source_id,
            status="recommended",
            genres=["Horror"],
        )
        higher_id = _seed_candidate(
            con,
            title="Tie Break Novel: A Novel",
            author="Tie Break Author",
            score=94.0,
            source_id=default_source_id,
            status="recommended",
            genres=["Romance"],
        )
        assert lower_id < higher_id

        older_feedback_id = int(
            con.execute(
                "INSERT INTO feedback(candidate_id, action) VALUES(?, 'restore')",
                (higher_id,),
            ).lastrowid
        )
        newer_feedback_id = int(
            con.execute(
                "INSERT INTO feedback(candidate_id, action) VALUES(?, 'restore')",
                (lower_id,),
            ).lastrowid
        )
        assert newer_feedback_id > older_feedback_id

        upsert_settings({"llm_rerank_enabled": "0"}, connection=con)

    enrichment_calls: list[str] = []
    original_attach_publication_years = main_module.attach_publication_years
    original_fetch_active_loans = main_module.fetch_active_loans_by_candidate_ids
    original_fetch_awards = main_module.fetch_awards_by_candidate_ids

    def track_pub_years(*args, **kwargs):
        enrichment_calls.append("attach_publication_years")
        return original_attach_publication_years(*args, **kwargs)

    def track_loans(*args, **kwargs):
        enrichment_calls.append("fetch_active_loans_by_candidate_ids")
        return original_fetch_active_loans(*args, **kwargs)

    def track_awards(*args, **kwargs):
        enrichment_calls.append("fetch_awards_by_candidate_ids")
        return original_fetch_awards(*args, **kwargs)

    with TestClient(app, headers=headers) as client:
        discover_res = client.get(
            "/api/overview",
            params={
                "view": "discover",
                "track_impressions": "false",
            },
        )
        assert discover_res.status_code == 200
        discover_genres = discover_res.json()["recommendation_genres"]

        monkeypatch.setattr(main_module, "attach_publication_years", track_pub_years)
        monkeypatch.setattr(
            main_module, "fetch_active_loans_by_candidate_ids", track_loans
        )
        monkeypatch.setattr(main_module, "fetch_awards_by_candidate_ids", track_awards)
        enrichment_calls.clear()

        opt_in_res = client.get(
            "/api/overview",
            params={
                "view": "sources",
                "track_impressions": "false",
                "include_recommendation_genres": "true",
            },
        )

    assert opt_in_res.status_code == 200
    opt_in_genres = opt_in_res.json()["recommendation_genres"]
    assert opt_in_genres == discover_genres
    assert "group:Horror" in opt_in_genres
    assert "group:Romance" not in opt_in_genres
    assert enrichment_calls == []


def test_discover_and_sources_overview_use_untruncated_genre_groups_past_index_seven(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed_workspace(tmp_path, monkeypatch)
    headers = authenticated_headers()

    with transaction() as con:
        con.execute("DELETE FROM candidates WHERE status='recommended'")
        default_source_id = int(
            con.execute("SELECT id FROM sources WHERE is_default=1 LIMIT 1").fetchone()[0]
        )
        subjects = [
            "Fiction",
            "Subject 1",
            "Subject 2",
            "Subject 3",
            "Subject 4",
            "Subject 5",
            "Subject 6",
            "Subject 7",
            "Science fiction",
        ]
        seeded_id = _seed_candidate(
            con,
            title="Deep Space Chronicle",
            author="Author Nine Subjects",
            score=96.0,
            source_id=default_source_id,
            status="recommended",
            genres=subjects,
        )
        upsert_settings({"llm_rerank_enabled": "0"}, connection=con)

    with TestClient(app, headers=headers) as client:
        discover_res = client.get(
            "/api/overview",
            params={
                "view": "discover",
                "track_impressions": "false",
            },
        )
        sources_res = client.get(
            "/api/overview",
            params={
                "view": "sources",
                "track_impressions": "false",
                "include_recommendation_genres": "true",
            },
        )
        sf_recs_res = client.get(
            "/api/recommendations",
            params={
                "status": "recommended",
                "genre": "group:Science fiction",
            },
        )
        general_recs_res = client.get(
            "/api/recommendations",
            params={
                "status": "recommended",
                "genre": "group:General fiction",
            },
        )

    assert discover_res.status_code == 200
    assert sources_res.status_code == 200
    discover_genres = discover_res.json()["recommendation_genres"]
    sources_genres = sources_res.json()["recommendation_genres"]
    assert discover_genres == ["group:Science fiction"]
    assert sources_genres == ["group:Science fiction"]
    assert "group:General fiction" not in discover_genres
    assert "group:General fiction" not in sources_genres

    assert sf_recs_res.status_code == 200
    assert [item["id"] for item in sf_recs_res.json()] == [seeded_id]
    assert general_recs_res.status_code == 200
    assert general_recs_res.json() == []




