import asyncio
from pathlib import Path

import httpx
import pytest

from afterword_engine import ingestion, source_fetch_state
from afterword_engine.config import settings
from afterword_engine.database import initialize, row, rows, transaction
from afterword_engine.main import handle_job

FEED_URL = "https://books.example/feed.json"


class Feed:
    def __init__(self) -> None:
        self.titles = ["The Long Orbit", "A Quiet Harbour"]
        self.etag: str | None = None
        self.requests: list[httpx.Headers] = []

    def respond(self, headers: httpx.Headers) -> httpx.Response:
        self.requests.append(headers)
        if self.etag and headers.get("if-none-match") == self.etag:
            return httpx.Response(304)
        items = [
            {
                "id": title,
                "url": f"https://books.example/{title.replace(' ', '-')}",
                "title": title,
                "authors": [{"name": "Ada Writer"}],
                "book_title": title,
                "book_author": "Ada Writer",
            }
            for title in self.titles
        ]
        return httpx.Response(
            200,
            headers={"etag": self.etag} if self.etag else {},
            json={"version": "https://jsonfeed.org/version/1.1", "title": "Books", "items": items},
        )


@pytest.fixture()
def feed(tmp_path: Path, monkeypatch) -> Feed:
    previous = settings.db
    settings.db = str(tmp_path / "fetch-state.db")
    initialize(seed_demo=False)
    with transaction() as con:
        con.execute("UPDATE sources SET enabled=0")
        con.execute("INSERT INTO sources(name,url,kind) VALUES('Feed',?,'rss')", (FEED_URL,))
    served = Feed()

    class Response:
        def __init__(self, headers):
            self.response = served.respond(httpx.Headers(headers or {}))
            self.response.request = httpx.Request("GET", FEED_URL)

        async def __aenter__(self):
            return self.response

        async def __aexit__(self, *args):
            return False

    async def unenriched(items, **kwargs):
        return items

    monkeypatch.setattr(
        ingestion, "_request_pinned", lambda *args, headers=None, **kwargs: Response(headers)
    )
    monkeypatch.setattr(ingestion, "enrich_book_metadata", unenriched)
    yield served
    settings.db = previous


def source() -> dict:
    return row("SELECT * FROM sources WHERE url=?", (FEED_URL,))


def titles() -> set[str]:
    return {item["title"] for item in rows("SELECT title FROM candidates")}


def scheduled_sync() -> dict:
    with transaction() as con:
        con.execute(
            "UPDATE sources SET last_attempted_at='2000-01-01 00:00:00',"
            "last_scanned_at='2000-01-01 00:00:00' WHERE url=?",
            (FEED_URL,),
        )
        # Stand in for the quality audit, which needs the live catalogs.
        con.execute("UPDATE candidate_quality SET quality_status='accepted'")
    return asyncio.run(handle_job("sync_due"))


@pytest.fixture()
def scored(monkeypatch) -> list[int]:
    calls: list[int] = []

    async def score_all(*args, **kwargs):
        calls.append(1)
        return 2

    async def no_audit(**kwargs):
        return {}

    async def no_metadata():
        return 0

    monkeypatch.setattr("afterword_engine.main.score_all", score_all)
    monkeypatch.setattr("afterword_engine.main.audit_candidates", no_audit)
    monkeypatch.setattr("afterword_engine.main.refresh_missing_candidate_metadata", no_metadata)
    return calls


def test_unchanged_scheduled_sync_succeeds_without_storing_or_rescoring(feed, scored) -> None:
    assert scheduled_sync()["scored"] == 2
    with transaction() as con:
        con.execute("UPDATE candidates SET updated_at='2000-01-01 00:00:00'")
        con.execute("UPDATE sources SET last_status='error:timed out'")
    feed.titles.reverse()

    result = scheduled_sync()

    assert result["scored"] == 0 and len(scored) == 1
    assert result["collected"] == 2
    assert source()["last_status"] == "ok:2"
    assert not source()["last_scanned_at"].startswith("2000")
    assert {item["updated_at"] for item in rows("SELECT updated_at FROM candidates")} == {
        "2000-01-01 00:00:00"
    }


def test_audit_status_change_alone_rescores(feed, scored, monkeypatch) -> None:
    scheduled_sync()

    async def quarantine(**kwargs):
        with transaction() as con:
            con.execute("UPDATE candidate_quality SET quality_status='quarantine'")
        return {}

    monkeypatch.setattr("afterword_engine.main.audit_candidates", quarantine)
    scheduled_sync()

    assert len(scored) == 2


def test_changed_items_are_stored_and_rescored(feed, scored) -> None:
    scheduled_sync()
    feed.titles = ["The Long Orbit", "Salt and Signal"]

    scheduled_sync()

    assert titles() == {"The Long Orbit", "Salt and Signal"}
    assert len(scored) == 2


def test_validators_turn_an_unchanged_feed_into_a_304(feed, scored) -> None:
    feed.etag = '"v1"'
    scheduled_sync()

    result = scheduled_sync()

    assert feed.requests[-1]["if-none-match"] == '"v1"'
    assert result["errors"] == [] and result["collected"] == 2
    assert source()["last_status"] == "ok:2"
    assert titles() == {"The Long Orbit", "A Quiet Harbour"}
    assert len(scored) == 1


@pytest.mark.parametrize("kind", ["sync", "source"])
def test_manual_sync_fetches_and_rescores_in_full(feed, scored, kind) -> None:
    feed.etag = '"v1"'
    scheduled_sync()

    asyncio.run(handle_job("sync" if kind == "sync" else f"source:{source()['id']}"))

    assert "if-none-match" not in feed.requests[-1]
    assert len(scored) == 2


@pytest.mark.parametrize(
    "invalidate",
    [
        "DELETE FROM candidates WHERE title='A Quiet Harbour'",
        "UPDATE sources SET filters='{\"exclude_genres\": [\"horror\"]}'",
        "UPDATE source_fetch_state SET state=json_set(state,'$.key','older parser or URL')",
        "UPDATE source_fetch_state SET state=json_set(state,'$.stored_at','2000-01-01T00:00:00+00:00')",
    ],
)
def test_outdated_state_forces_a_full_fetch(feed, scored, invalidate) -> None:
    feed.etag = '"v1"'
    scheduled_sync()
    with transaction() as con:
        con.execute(invalidate)

    scheduled_sync()

    assert "if-none-match" not in feed.requests[-1]
    assert titles() == {"The Long Orbit", "A Quiet Harbour"}


def test_failed_store_saves_no_state(feed, scored, monkeypatch) -> None:
    def fail(*args, **kwargs):
        raise RuntimeError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr(ingestion, "_persist_scanned_candidate_items", fail)
        scheduled_sync()

    assert rows("SELECT * FROM source_fetch_state") == []


def test_failed_manual_sync_leaves_the_next_scheduled_one_full(feed, scored, monkeypatch) -> None:
    feed.etag = '"v1"'
    scheduled_sync()

    def fail(*args, **kwargs):
        raise RuntimeError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr(ingestion, "_persist_scanned_candidate_items", fail)
        with pytest.raises(RuntimeError):
            asyncio.run(handle_job(f"source:{source()['id']}"))

    scheduled_sync()

    assert "if-none-match" not in feed.requests[-1]


def test_idle_sync_rescores_after_a_day(feed, scored) -> None:
    scheduled_sync()
    with transaction() as con:
        con.execute(
            "UPDATE settings SET value='2000-01-01T00:00:00+00:00' WHERE key='scores_refreshed_at'"
        )

    scheduled_sync()

    assert len(scored) == 2
    assert source_fetch_state.scores_are_fresh()


def test_idle_sync_checks_score_policy_and_reference_switch(feed, scored, monkeypatch) -> None:
    from afterword_engine import scoring_evidence

    monkeypatch.setattr(settings, "community_ratings_enabled", True)
    scheduled_sync()
    scheduled_sync()
    assert len(scored) == 1
    with transaction() as con:
        # Pre-upgrade installations have a timestamp only.
        con.execute("DELETE FROM settings WHERE key='scores_refreshed_policy'")
    scheduled_sync()
    assert len(scored) == 2
    monkeypatch.setattr(settings, "community_ratings_enabled", False)
    assert not source_fetch_state.scores_are_fresh()
    scheduled_sync()
    scheduled_sync()
    assert len(scored) == 3
    monkeypatch.setattr(scoring_evidence, "SCORING_POLICY_VERSION", "changed")
    scheduled_sync()
    scheduled_sync()
    assert len(scored) == 4
    assert source_fetch_state.scores_are_fresh()


def test_catalog_only_scores_are_invalidated_when_community_ratings_are_disabled(feed, scored, monkeypatch):
    monkeypatch.setattr("afterword_engine.book_reference.configured_book_reference", lambda: None)
    monkeypatch.setattr(settings, "community_ratings_enabled", True)
    scheduled_sync()
    assert source_fetch_state.scores_are_fresh()
    monkeypatch.setattr(settings, "community_ratings_enabled", False)
    assert not source_fetch_state.scores_are_fresh()
    scheduled_sync()
    assert len(scored) == 2


def test_freshness_tracks_active_prompt_policy_and_available_optional_references(feed, scored, monkeypatch):
    from dataclasses import replace

    from afterword_engine import llm_scoring, open_catalog, reader_model

    monkeypatch.setattr(settings, "community_ratings_enabled", True)
    monkeypatch.setattr(settings, "anthropic_api_key", "")
    monkeypatch.setattr(settings, "llm_scoring_model", next(iter(llm_scoring.MODEL_PRICES)))
    monkeypatch.setattr(settings, "llm_taste_enabled", False)
    scheduled_sync()
    assert source_fetch_state.scores_are_fresh()
    monkeypatch.setattr(settings, "llm_taste_enabled", True)
    assert source_fetch_state.scores_are_fresh()  # Inactive without a key.
    monkeypatch.setattr(settings, "anthropic_api_key", "test-only")
    assert not source_fetch_state.scores_are_fresh()
    assert "test-only" not in source_fetch_state._score_policy()
    scheduled_sync()
    assert source_fetch_state.scores_are_fresh()
    monkeypatch.setattr(settings, "llm_taste_enabled", False)
    assert not source_fetch_state.scores_are_fresh()
    scheduled_sync()
    monkeypatch.setattr(reader_model, "configured_reader_model", lambda: None)
    assert not source_fetch_state.scores_are_fresh()
    scheduled_sync()
    catalog = open_catalog.configured_open_catalog()
    assert open_catalog.SUBJECTS_SHA256 in source_fetch_state._score_policy()
    monkeypatch.setattr(open_catalog, "configured_open_catalog", lambda: replace(catalog, library=None))
    assert not source_fetch_state.scores_are_fresh()
    scheduled_sync()
    monkeypatch.setattr(open_catalog, "configured_open_catalog", lambda: None)
    assert not source_fetch_state.scores_are_fresh()
    scheduled_sync()
    assert source_fetch_state.scores_are_fresh()
    assert len(scored) == 6


def test_failed_scoring_is_retried_by_the_next_sync(feed, scored, monkeypatch) -> None:
    async def fail(*args, **kwargs):
        raise RuntimeError("scoring failed")

    scheduled_sync()
    feed.titles.append("Salt and Signal")
    with monkeypatch.context() as patch:
        patch.setattr("afterword_engine.main.score_all", fail)
        with pytest.raises(RuntimeError):
            scheduled_sync()

    scheduled_sync()

    assert len(scored) == 2


def test_edit_after_publication_cannot_mark_old_scores_fresh(feed, scored, monkeypatch):
    from afterword_engine.rebuild_scheduling import schedule_eager_rescore_if_needed

    jobs = []
    monkeypatch.setattr(
        "afterword_engine.main.queue_llm_scoring_if_needed",
        lambda: jobs.append(schedule_eager_rescore_if_needed()),
    )
    monkeypatch.setattr("afterword_engine.main.queue_digest_if_due", lambda: pytest.fail("stale digest"))
    result = asyncio.run(handle_job("score"))
    assert scored == [1]
    assert result == {"scored": 0, "digest_job_id": None, "followup_job_id": jobs[0]}
    assert not source_fetch_state.scores_are_fresh()


def test_rebuild_cannot_defer_to_itself_or_schedule_predictions_from_stale_scores(feed, monkeypatch):
    from afterword_engine import main
    from afterword_engine.rebuild_scheduling import schedule_eager_rescore_if_needed

    pending = []

    async def rebuild(*args):
        pending.append(schedule_eager_rescore_if_needed())
        return {"embeddings": 3, "scored": 0, "backend": "local", "model": "hashing-768"}

    with transaction() as con:
        con.execute("INSERT INTO jobs(id,kind,status) VALUES('current','rebuild_embeddings','running')")
        source_fetch_state.mark_scores_fresh(con)
    monkeypatch.setattr(main, "rebuild_all_embeddings", rebuild)
    monkeypatch.setattr(main, "_prune_stale_embeddings", lambda *_: None)
    monkeypatch.setattr(main, "queue_llm_scoring_if_needed", lambda: pytest.fail("stale predictions"))
    result = asyncio.run(main.handle_job("rebuild_embeddings"))
    assert result == {"embeddings": 3, "scored": 0, "followup_job_id": pending[0]}
    assert rows("SELECT id FROM jobs WHERE kind='score' AND status='queued'") == [{"id": pending[0]}]
    assert not source_fetch_state.scores_are_fresh()


def test_new_policy_reconsiders_predictions_on_unchanged_scheduled_sync(feed, scored, monkeypatch):
    from afterword_engine import llm_scoring

    monkeypatch.setattr(settings, "anthropic_api_key", "test-only")
    monkeypatch.setattr(settings, "llm_scoring_model", next(iter(llm_scoring.MODEL_PRICES)))
    monkeypatch.setattr(settings, "llm_taste_enabled", False)
    assert scheduled_sync()["scored"] == 2
    with transaction() as con:
        con.execute("UPDATE candidates SET status='recommended' WHERE source_id=?", (source()["id"],))
        con.executemany(
            "INSERT INTO reads(title, author, rating, source) VALUES(?, ?, 4, 'test')",
            [(f"Read {i}", f"Author {i}") for i in range(llm_scoring.MIN_RATED_READS)],
        )
    assert not rows("SELECT id FROM jobs WHERE kind='llm_scores'")
    monkeypatch.setattr(settings, "llm_taste_enabled", True)
    assert scheduled_sync()["scored"] == 2
    jobs = rows("SELECT id FROM jobs WHERE kind='llm_scores' AND status='queued'")
    assert len(jobs) == 1
    assert source_fetch_state.scores_are_fresh()
    assert scheduled_sync()["scored"] == 0
    assert rows("SELECT id FROM jobs WHERE kind='llm_scores'") == jobs


def test_v9_marker_requires_one_rescore_after_upgrade(feed, scored, monkeypatch):
    from afterword_engine.main import _queue_score_policy_upgrade
    from afterword_engine.scoring_evidence import V9_SCORING_POLICY_VERSION, V10_SCORING_POLICY_VERSION

    monkeypatch.setattr(settings, "anthropic_api_key", "")
    assert scheduled_sync()["scored"] == 2
    with transaction() as con:
        # The score stub only returns a count. Model the previously published page.
        con.execute("UPDATE candidates SET status='recommended', score=64")
        con.execute(
            "UPDATE settings SET value=replace(value,?,?) WHERE key='scores_refreshed_policy'",
            (V10_SCORING_POLICY_VERSION, V9_SCORING_POLICY_VERSION),
        )
    assert not source_fetch_state.scores_are_fresh()
    assert source_fetch_state.stored_scores_need_new_policy()
    _queue_score_policy_upgrade()
    _queue_score_policy_upgrade()
    assert len(rows("SELECT id FROM jobs WHERE kind='score' AND status='queued'")) == 1
    assert asyncio.run(handle_job("score"))["scored"] == 2
    assert not source_fetch_state.stored_scores_need_new_policy()
    assert not rows("SELECT id FROM jobs WHERE kind='llm_scores'")


def test_changed_policy_rescores_a_shortlist_without_due_sources_once(feed, scored, monkeypatch):
    from afterword_engine.main import _queue_score_policy_upgrade

    monkeypatch.setattr(settings, "community_ratings_enabled", True)
    monkeypatch.setattr(settings, "anthropic_api_key", "")
    _queue_score_policy_upgrade()
    assert not rows("SELECT id FROM jobs WHERE kind='score'")
    assert scheduled_sync()["scored"] == 2
    with transaction() as con:
        con.execute("UPDATE candidates SET status='saved', score=64")
        con.execute("UPDATE sources SET enabled=0")
        con.execute("UPDATE settings SET value='2000-01-01' WHERE key='scores_refreshed_at'")
    assert not source_fetch_state.scores_are_fresh()
    assert not source_fetch_state.stored_scores_need_new_policy()
    monkeypatch.setattr(settings, "community_ratings_enabled", False)
    assert source_fetch_state.stored_scores_need_new_policy()
    _queue_score_policy_upgrade()
    _queue_score_policy_upgrade()
    jobs = rows("SELECT id FROM jobs WHERE kind='score' AND status='queued'")
    assert len(jobs) == 1
    assert asyncio.run(handle_job("score"))["scored"] == 2
    assert not source_fetch_state.stored_scores_need_new_policy()
    assert not rows("SELECT id FROM jobs WHERE kind='llm_scores'")
    with transaction() as con:
        con.execute("DELETE FROM settings WHERE key='scores_refreshed_policy'")
    assert source_fetch_state.stored_scores_need_new_policy()
