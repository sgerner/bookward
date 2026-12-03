"""Regression tests for view-scoped /api/overview loads and non-Discover guardrails."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
import pytest

from auth_helpers import authenticated_headers
import afterword_engine.database as engine_database
from afterword_engine import llm_reranker, main as main_module, profiles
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
            "Biography",
            "Literary Fiction",
            "Thriller",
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
            "Fantasy",
            "Science Fiction",
            "Space Opera",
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
