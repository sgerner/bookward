import asyncio
import json
import time

import anthropic
import httpx2
import numpy as np
import pytest

from afterword_engine import jobs, llm_scoring, main
from afterword_engine.config import settings
from afterword_engine.database import connect, initialize, row, rows, transaction
from afterword_engine.main import handle_job
from afterword_engine.profiles import auth_connect, initialize_auth
from afterword_engine.ranking import is_caveat_explanation, rank_candidates
from afterword_engine.scoring import score_all
from afterword_engine.scoring_evidence import (
    load_scoring_batch,
    verify_scoring_batch_replay,
)

MODEL = "claude-sonnet-5-6"


class FlatEmbedder:
    name = "local"
    model = "flat"

    async def embed(self, texts):
        return np.ones((len(texts), 4), dtype=np.float32)


@pytest.fixture()
def library(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "llm.db"))
    monkeypatch.setattr(settings, "anthropic_api_key", "test-value")
    monkeypatch.setattr(settings, "llm_scoring_model", MODEL)
    monkeypatch.setattr(settings, "llm_scoring_monthly_budget_usd", 10.0)
    initialize()
    initialize_auth()
    with transaction() as con:
        con.execute("DELETE FROM candidates")
        source_id = con.execute(
            "SELECT id FROM sources WHERE url='builtin://upcoming'"
        ).fetchone()[0]
        for index in range(25):
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) VALUES(?,?,?,?,'test')",
                (f"Read {index}", f"Writer {index}", 1 + index % 5, f"2025-01-{index + 1:02d}"),
            )
        for name in ("Alpha", "Beta", "Gamma"):
            cursor = con.execute(
                "INSERT INTO candidates(title,author,description,genres,status,normalized_key,source_id) "
                "VALUES(?,?,?,?,'recommended',?,?)",
                (name, f"{name} Author", "A description.", '["Fiction"]', name, source_id),
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.85 "
                "WHERE candidate_id=?",
                (cursor.lastrowid,),
            )
    return {row["title"]: row["id"] for row in rows("SELECT id,title FROM candidates")}


def api(requests, ratings, *, status=200, stop_reason="end_turn", save=50):
    def respond(request):
        requests.append(json.loads(request.content))
        if status != 200:
            return httpx2.Response(
                status, json={"type": "error", "error": {"type": "x", "message": "x"}}
            )
        text = json.dumps({"ratings": [{"n": n, "rating": r, "save": save} for n, r in ratings]})
        return httpx2.Response(
            200,
            json={
                "id": "msg_1", "type": "message", "role": "assistant", "model": MODEL,
                "stop_reason": stop_reason, "stop_sequence": None,
                "content": [{"type": "text", "text": text}],
                "usage": {
                    "input_tokens": 1000, "output_tokens": 1000,
                    "cache_creation_input_tokens": 1000, "cache_read_input_tokens": 1000,
                },
            },
        )

    return anthropic.AsyncAnthropic(
        api_key="test-value",
        max_retries=0,
        http_client=anthropic.DefaultAsyncHttpxClient(
            transport=httpx2.MockTransport(respond)
        ),
    )


def spent():
    with auth_connect() as con:
        row = con.execute("SELECT SUM(usd) FROM llm_spend").fetchone()
    return row[0] or 0.0


def refresh(client):
    return asyncio.run(llm_scoring.refresh_llm_scores(client))


def test_predictions_are_saved_once_and_history_is_the_cached_prefix(library):
    requests = []
    result = refresh(api(requests, [(1, 4.5), (2, 3.0), (3, 9.0), (7, 4.0)]))

    # Out-of-range ratings and unknown numbers are dropped.
    assert result["scored"] == 2
    assert result["score_job_id"]
    history, books = requests[0]["messages"][0]["content"]
    assert history["cache_control"] == {"type": "ephemeral"}
    assert "1 | Read 0 | Writer 0\n2 | Read 1 | Writer 1" in history["text"]
    assert "cache_control" not in books
    assert "temperature" not in requests[0]
    assert spent() == pytest.approx(0.002 + 0.0025 + 0.0002 + 0.010)

    # The book without a usable prediction is not paid for again right away.
    assert refresh(api(requests, []))["skipped"] == "nothing_to_score"
    assert llm_scoring.queue_llm_scoring_if_needed() is None
    assert len(requests) == 1

    # A week later only that book is retried, behind the same cached prefix.
    with transaction() as con:
        con.execute("UPDATE predicted_ratings SET scored_at=datetime('now','-8 days')")
    refresh(api(requests, [(1, 3.5)]))
    assert requests[1]["messages"][0]["content"][0] == history
    assert "2 | " not in requests[1]["messages"][0]["content"][1]["text"]


def test_a_few_new_books_wait_but_a_large_group_does_not(library, monkeypatch):
    refresh(api([], [(1, 4.5), (2, 3.0), (3, 2.0)]))
    with transaction() as con:
        con.execute(
            "INSERT INTO candidates(title,author,status,normalized_key) "
            "VALUES('Delta','Delta Author','recommended','delta')"
        )
    assert llm_scoring.queue_llm_scoring_if_needed() is None
    monkeypatch.setattr(llm_scoring, "MIN_PENDING_BOOKS", 1)
    assert llm_scoring.queue_llm_scoring_if_needed()


def test_a_failed_refresh_keeps_the_earlier_prediction(library, monkeypatch):
    refresh(api([], [(1, 4.5), (2, 3.0), (3, 2.0)]))
    monkeypatch.setattr(llm_scoring, "REFRESH_AFTER_RATINGS", 0)
    monkeypatch.setattr(llm_scoring, "MIN_PENDING_BOOKS", 1)
    refresh(api([], [], stop_reason="refusal"))
    assert {
        r["predicted_rating"] for r in rows("SELECT predicted_rating FROM predicted_ratings")
    } == {4.5, 3.0, 2.0}


def test_the_client_never_retries_outside_the_ledger(library, monkeypatch):
    options = {}
    fake = api([], [(1, 4.0)])

    def client(**kwargs):
        options.update(kwargs)
        return fake

    monkeypatch.setattr(llm_scoring.anthropic, "AsyncAnthropic", client)
    refresh(None)
    assert options["max_retries"] == 0


def test_checking_a_book_uses_its_saved_prediction(library):
    from afterword_engine.scoring import score_single_book

    def check():
        return asyncio.run(
            score_single_book(
                title="Alpha", author="Alpha Author", enrich=False, embedder=FlatEmbedder()
            )
        )["score"]

    before = check()
    with transaction() as con:
        con.executemany(
            "INSERT INTO predicted_ratings(candidate_id,predicted_rating,model,history_size) "
            "VALUES(?,?,?,25)",
            [(library["Alpha"], 2.5, MODEL), (library["Beta"], 3.5, MODEL)],
        )
    assert check() == pytest.approx(before - 10, abs=0.11)


def test_predictions_refresh_after_enough_new_ratings(library, monkeypatch):
    refresh(api([], [(1, 4.5), (2, 3.0), (3, 2.0)]))
    monkeypatch.setattr(llm_scoring, "REFRESH_AFTER_RATINGS", 2)
    monkeypatch.setattr(llm_scoring, "MIN_PENDING_BOOKS", 1)
    assert llm_scoring.queue_llm_scoring_if_needed() is None
    with transaction() as con:
        con.execute("DELETE FROM reads WHERE title IN ('Read 1','Read 2')")
    assert llm_scoring.queue_llm_scoring_if_needed()


def test_budget_stops_requests_before_they_are_sent(library, monkeypatch):
    monkeypatch.setattr(settings, "llm_scoring_monthly_budget_usd", 0.01)
    requests = []
    assert refresh(api(requests, [(1, 4.0)]))["skipped"] == "monthly_budget_reached"
    assert requests == []
    assert spent() == 0


def test_budget_reservation_is_cumulative(library):
    assert llm_scoring.reserve_spend("2026-12", 6.0)
    assert not llm_scoring.reserve_spend("2026-12", 6.0)
    assert llm_scoring.reserve_spend("2027-01", 6.0)
    llm_scoring.adjust_spend("2026-12", -5.0)
    assert llm_scoring.reserve_spend("2026-12", 6.0)


def test_api_errors_release_the_reservation_and_save_nothing(library):
    with pytest.raises(llm_scoring.LLMScoringError) as exc_info:
        refresh(api([], [], status=401))
    assert exc_info.value.retryable is False
    assert "401" in str(exc_info.value)
    assert exc_info.value.result == {"scored": 0, "usd": 0.0}
    assert spent() == 0


def test_unusable_responses_are_paid_for_but_not_saved(library):
    result = refresh(api([], [(1, 4.0)], stop_reason="max_tokens"))
    assert result["scored"] == 0
    assert "score_job_id" not in result
    assert spent() > 0


@pytest.mark.parametrize(
    ("field", "value"),
    [("anthropic_api_key", ""), ("llm_scoring_model", ""), ("llm_scoring_model", "other")],
)
def test_disabled_without_a_key_and_supported_model(library, monkeypatch, field, value):
    refresh(api([], [(1, 4.5), (2, 3.0), (3, 2.0)]))
    monkeypatch.setattr(settings, field, value)
    requests = []
    assert refresh(api(requests, [(1, 4.0)]))["skipped"] == "not_configured"
    assert requests == []
    candidates = [{"id": library["Alpha"]}]
    llm_scoring.attach_llm_scores(candidates)
    assert candidates == [{"id": library["Alpha"]}]


def test_saved_predictions_lead_the_score_and_replay_exactly(library):
    asyncio.run(score_all(embedder=FlatEmbedder()))
    before = {r["title"]: r["score"] for r in rows("SELECT title,score FROM candidates")}
    with transaction() as con:
        con.executemany(
            "INSERT INTO predicted_ratings(candidate_id,predicted_rating,model,history_size) "
            "VALUES(?,?,?,25)",
            [(library["Alpha"], 2.5, MODEL), (library["Beta"], 3.5, MODEL)],
        )
    asyncio.run(score_all(embedder=FlatEmbedder()))
    after = {r["title"]: r for r in rows("SELECT * FROM candidates")}

    assert after["Alpha"]["score"] == pytest.approx(before["Alpha"] - 10, abs=0.11)
    assert after["Beta"]["score"] == pytest.approx(before["Beta"] + 10, abs=0.11)
    assert after["Gamma"]["score"] == before["Gamma"]
    assert "Predicted 3.5 of 5 from your reading history" in json.loads(
        after["Beta"]["explanation"]
    )
    assert "Reduced: predicted 2.5 of 5 from your reading history" in json.loads(
        after["Alpha"]["explanation"]
    )
    with connect() as con:
        batch = load_scoring_batch(con, after["Beta"]["score_batch_id"])
    assert verify_scoring_batch_replay(batch)["matches_archived"] is True


def test_score_job_queues_scoring_and_the_job_runs_it(library, monkeypatch):
    from afterword_engine import main

    async def scored(*_args, **_kwargs):
        return 3

    monkeypatch.setattr(main, "score_all", scored)
    asyncio.run(handle_job("score"))
    assert rows("SELECT kind FROM jobs WHERE kind='llm_scores' AND status='queued'")

    client = api([], [(1, 4.0), (2, 3.0), (3, 2.0)])
    monkeypatch.setattr(llm_scoring.anthropic, "AsyncAnthropic", lambda **_: client)
    assert asyncio.run(handle_job("llm_scores"))["scored"] == 3


def decide(count, *, saved, start=0):
    with transaction() as con:
        for index in range(start, start + count):
            name = f"{'Saved' if saved else 'Rejected'} {index}"
            candidate_id = con.execute(
                "INSERT INTO candidates(title,author,status,normalized_key,release_date,"
                "genres,description) VALUES(?,?,?,?,'2024-05-01','[\"Fiction\",\"Space\"]',"
                "'<p>A | long</p>\nstory.')",
                (name, "Someone", "saved" if saved else "rejected", name),
            ).lastrowid
            con.execute(
                "INSERT INTO feedback(candidate_id,action) VALUES(?,?)",
                (candidate_id, "save" if saved else "reject"),
            )


def test_past_decisions_join_the_prompt_once_both_kinds_are_common(library):
    decide(10, saved=False)
    decide(9, saved=True)
    assert llm_scoring.load_decisions() == []
    requests = []
    refresh(api(requests, [(1, 4.0)]))
    assert "PAST DECISIONS" not in requests[0]["messages"][0]["content"][0]["text"]
    # A save chance with nothing to learn from is not kept.
    assert rows("SELECT 1 FROM predicted_ratings WHERE save_chance IS NOT NULL") == []

    decide(1, saved=True, start=9)
    with transaction() as con:
        con.execute("DELETE FROM predicted_ratings")
    refresh(api(requests, [(1, 4.0)]))
    history = requests[1]["messages"][0]["content"][0]["text"]
    assert "rejected | Rejected 0 | Someone | 2024 | Fiction, Space | A / long story." in history
    assert "saved | Saved 0 | Someone | 2024 | Fiction, Space | A / long story." in history
    books = requests[1]["messages"][0]["content"][1]["text"]
    assert "| Fiction | A description." in books
    assert rows("SELECT save_chance FROM predicted_ratings WHERE save_chance=50")


def test_undone_decisions_are_left_out(library):
    decide(11, saved=False)
    decide(10, saved=True)
    with transaction() as con:
        con.execute("UPDATE candidates SET status='recommended' WHERE title='Rejected 0'")
    titles = {item["title"] for item in llm_scoring.load_decisions()}
    assert "Rejected 1" in titles and "Rejected 0" not in titles


def test_save_chance_moves_the_score_except_for_saved_books(library):
    with transaction() as con:
        con.execute("UPDATE candidates SET status='saved' WHERE title='Gamma'")
        con.executemany(
            "INSERT INTO predicted_ratings"
            "(candidate_id,predicted_rating,save_chance,model,history_size) VALUES(?,3,?,?,25)",
            [
                (library["Alpha"], 20, MODEL),
                (library["Beta"], 60, MODEL),
                (library["Gamma"], 99, MODEL),
            ],
        )
    candidates = [{"id": library[name]} for name in ("Alpha", "Beta", "Gamma")]
    llm_scoring.attach_llm_scores(candidates)
    assert [item["llm_adjustment"] for item in candidates] == [-12.0, 12.0, 0.0]


def test_the_rating_counts_half_once_a_save_chance_exists(library):
    with transaction() as con:
        con.execute("UPDATE candidates SET status='saved' WHERE title='Gamma'")
        con.executemany(
            "INSERT INTO predicted_ratings"
            "(candidate_id,predicted_rating,save_chance,model,history_size) VALUES(?,?,50,?,25)",
            [
                (library["Alpha"], 2.0, MODEL),
                (library["Beta"], 3.0, MODEL),
                (library["Gamma"], 4.0, MODEL),
            ],
        )
    candidates = [{"id": library[name]} for name in ("Alpha", "Beta", "Gamma")]
    llm_scoring.attach_llm_scores(candidates)
    # Center is computed from active Discover books (Alpha=2.0, Beta=3.0 -> 2.5);
    # Gamma is saved and receives a rating-only adjustment at full POINTS_PER_STAR.
    assert [item["llm_adjustment"] for item in candidates] == [-5.0, 5.0, 30.0]


def test_centering_excludes_rejected_saved_and_non_discover_rows(library):
    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE url='builtin://upcoming'"
        ).fetchone()[0]
        # Keep Alpha and Beta as active recommended; convert Gamma to saved and add a second saved
        # plus an imported book, 10 rejected books, and read/hidden/dnf rows.
        con.execute("UPDATE candidates SET status='saved' WHERE title='Gamma'")
        saved_2_id = con.execute(
            "INSERT INTO candidates(title,author,status,normalized_key,source_id) "
            "VALUES('Saved 2','Author','saved','saved-2',?)",
            (source_id,),
        ).lastrowid
        imported_id = con.execute(
            "INSERT INTO candidates(title,author,status,normalized_key,source_id) "
            "VALUES('Imported 1','Author','imported','imported-1',?)",
            (source_id,),
        ).lastrowid
        rejected_ids = [
            con.execute(
                "INSERT INTO candidates(title,author,status,normalized_key,source_id) "
                "VALUES(?,'Author','rejected',?,?)",
                (f"Rejected {index}", f"rejected-{index}", source_id),
            ).lastrowid
            for index in range(10)
        ]
        other_ids = [
            con.execute(
                "INSERT INTO candidates(title,author,status,normalized_key,source_id) "
                "VALUES(?,'Author',?,?,?)",
                (f"Status {status}", status, f"status-{status}", source_id),
            ).lastrowid
            for status in ("read", "hidden", "dnf")
        ]
        con.executemany(
            "INSERT INTO predicted_ratings"
            "(candidate_id,predicted_rating,save_chance,model,history_size) VALUES(?,?,?,?,25)",
            [
                (library["Alpha"], 3.8, 50.0, MODEL),
                (library["Beta"], 3.8, 50.0, MODEL),
                (library["Gamma"], 4.5, 90.0, MODEL),
                (saved_2_id, 4.5, 90.0, MODEL),
                (imported_id, 4.3, 85.0, MODEL),
                *[(cid, 2.8, 10.0, MODEL) for cid in rejected_ids],
                *[(cid, 2.0, 5.0, MODEL) for cid in other_ids],
            ],
        )

    candidates = [
        {"id": library["Alpha"]},
        {"id": library["Beta"]},
        {"id": library["Gamma"]},
        {"id": saved_2_id},
        {"id": imported_id},
    ]
    llm_scoring.attach_llm_scores(candidates)
    # Active Discover center is (3.8, 50.0): both recommended books stay neutral at 0.0.
    assert candidates[0]["llm_adjustment"] == 0.0
    assert candidates[1]["llm_adjustment"] == 0.0
    # Saved and imported keep their predicted rating and rating-only adjustment (no save_chance).
    assert candidates[2]["llm_predicted_rating"] == 4.5
    assert candidates[2]["llm_adjustment"] == pytest.approx((4.5 - 3.8) * 20.0)
    assert candidates[3]["llm_predicted_rating"] == 4.5
    assert candidates[3]["llm_adjustment"] == pytest.approx((4.5 - 3.8) * 20.0)
    assert candidates[4]["llm_predicted_rating"] == 4.3
    assert candidates[4]["llm_adjustment"] == pytest.approx((4.3 - 3.8) * 20.0)


def test_centering_includes_maybe_later_and_falls_back_to_saved_when_no_discover(library):
    with transaction() as con:
        con.execute("UPDATE candidates SET status='maybe_later' WHERE title='Beta'")
        con.execute("UPDATE candidates SET status='rejected' WHERE title='Gamma'")
        con.executemany(
            "INSERT INTO predicted_ratings"
            "(candidate_id,predicted_rating,save_chance,model,history_size) VALUES(?,?,?,?,25)",
            [
                (library["Alpha"], 3.0, 40.0, MODEL),
                (library["Beta"], 4.0, 60.0, MODEL),
                (library["Gamma"], 1.5, 5.0, MODEL),
            ],
        )
    candidates = [{"id": library["Alpha"]}, {"id": library["Beta"]}]
    llm_scoring.attach_llm_scores(candidates)
    # rating_center=3.5, chance_center=50.0 from recommended + maybe_later only.
    assert [item["llm_adjustment"] for item in candidates] == [-11.0, 11.0]

    # When no active Discover books have predictions, fall back to saved/imported only.
    with transaction() as con:
        con.execute("DELETE FROM predicted_ratings")
        con.execute("UPDATE candidates SET status='saved' WHERE title='Alpha'")
        con.execute("UPDATE candidates SET status='imported' WHERE title='Beta'")
        con.execute("UPDATE candidates SET status='rejected' WHERE title='Gamma'")
        con.executemany(
            "INSERT INTO predicted_ratings"
            "(candidate_id,predicted_rating,save_chance,model,history_size) VALUES(?,?,?,?,25)",
            [
                (library["Alpha"], 3.0, 80.0, MODEL),
                (library["Beta"], 4.0, 90.0, MODEL),
                (library["Gamma"], 1.0, 5.0, MODEL),
            ],
        )
    fallback_candidates = [{"id": library["Alpha"]}, {"id": library["Beta"]}]
    llm_scoring.attach_llm_scores(fallback_candidates)
    # Fallback rating_center=3.5 from saved + imported (Gamma rejected is ignored).
    assert [item["llm_adjustment"] for item in fallback_candidates] == [-10.0, 10.0]

    # When only rejected predictions exist, attach nothing.
    with transaction() as con:
        con.execute(
            "DELETE FROM predicted_ratings WHERE candidate_id IN (?,?)",
            (library["Alpha"], library["Beta"]),
        )
    rejected_only = [{"id": library["Gamma"]}]
    llm_scoring.attach_llm_scores(rejected_only)
    assert "llm_adjustment" not in rejected_only[0]


def test_unscored_new_arrival_ties_average_scored_discover_book_and_replays(library):
    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE url='builtin://upcoming'"
        ).fetchone()[0]
        # Make Alpha and Beta identical metadata to the unscored arrival Gamma.
        con.execute(
            "UPDATE candidates SET author='Shared Author', description='Same description.', "
            "genres='[\"Fiction\"]' WHERE title IN ('Alpha', 'Beta', 'Gamma')"
        )
        # Add 10 rejected books with low predictions and 2 saved books with high predictions.
        rejected_ids = [
            con.execute(
                "INSERT INTO candidates(title,author,description,genres,status,normalized_key,source_id) "
                "VALUES(?,'Other','Desc','[\"Fiction\"]','rejected',?,?)",
                (f"Rejected {index}", f"rej-parity-{index}", source_id),
            ).lastrowid
            for index in range(10)
        ]
        saved_ids = [
            con.execute(
                "INSERT INTO candidates(title,author,description,genres,status,normalized_key,source_id) "
                "VALUES(?,'Other','Desc','[\"Fiction\"]','saved',?,?)",
                (f"Saved {index}", f"sav-parity-{index}", source_id),
            ).lastrowid
            for index in range(2)
        ]
        con.executemany(
            "INSERT INTO predicted_ratings"
            "(candidate_id,predicted_rating,save_chance,model,history_size) VALUES(?,?,?,?,25)",
            [
                (library["Alpha"], 3.8, 50.0, MODEL),
                (library["Beta"], 3.8, 50.0, MODEL),
                *[(cid, 2.8, 10.0, MODEL) for cid in rejected_ids],
                *[(cid, 4.5, 90.0, MODEL) for cid in saved_ids],
            ],
        )

    asyncio.run(score_all(embedder=FlatEmbedder()))
    scored = {r["title"]: r for r in rows("SELECT * FROM candidates")}
    assert scored["Alpha"]["score"] == pytest.approx(scored["Gamma"]["score"])
    assert scored["Beta"]["score"] == pytest.approx(scored["Gamma"]["score"])
    with connect() as con:
        batch = load_scoring_batch(con, scored["Alpha"]["score_batch_id"])
    assert verify_scoring_batch_replay(batch)["matches_archived"] is True


def test_undone_later_feedback_preserves_standing_decisions(library):
    decide(10, saved=False)
    decide(10, saved=True)
    with transaction() as con:
        saved_0_id = con.execute(
            "SELECT id FROM candidates WHERE title='Saved 0'"
        ).fetchone()[0]
        rejected_0_id = con.execute(
            "SELECT id FROM candidates WHERE title='Rejected 0'"
        ).fetchone()[0]
        # Reader accidentally rejected a saved book and undid it.
        con.execute(
            "INSERT INTO feedback(candidate_id,action,undone_at) "
            "VALUES(?,'reject','2026-01-02T00:00:00Z')",
            (saved_0_id,),
        )
        # Reader accidentally saved a rejected book and undid it.
        con.execute(
            "INSERT INTO feedback(candidate_id,action,undone_at) "
            "VALUES(?,'save','2026-01-02T00:00:00Z')",
            (rejected_0_id,),
        )

    decisions = llm_scoring.load_decisions()
    assert len(decisions) == 20
    by_title = {item["title"]: bool(item["saved"]) for item in decisions}
    assert by_title["Saved 0"] is True
    assert by_title["Rejected 0"] is False

    # Undoing the only decision on a candidate and returning it to recommended omits it.
    decide(1, saved=False, start=10)
    with transaction() as con:
        only_id = con.execute(
            "SELECT id FROM candidates WHERE title='Rejected 10'"
        ).fetchone()[0]
        con.execute(
            "UPDATE feedback SET undone_at='2026-01-03T00:00:00Z' WHERE candidate_id=?",
            (only_id,),
        )
        con.execute("UPDATE candidates SET status='recommended' WHERE id=?", (only_id,))
    titles = {item["title"] for item in llm_scoring.load_decisions()}
    assert "Rejected 10" not in titles
    assert len(titles) == 20


def test_upgrading_rescores_old_predictions_but_keeps_using_them(library):
    refresh(api([], [(1, 4.0), (2, 3.0), (3, 2.0)]))
    assert llm_scoring._load_work(MODEL)[2] == []
    with transaction() as con:
        con.execute("DELETE FROM schema_migrations WHERE version=73")
    initialize()
    candidates = [{"id": candidate_id} for candidate_id in library.values()]
    llm_scoring.attach_llm_scores(candidates)
    assert all("llm_adjustment" in item for item in candidates)
    with transaction() as con:
        con.execute("UPDATE predicted_ratings SET scored_at='2020-01-01'")
    assert len(llm_scoring._load_work(MODEL)[2]) == 3


def test_attach_llm_scores_skips_when_profile_has_no_eligible_rated_reads(library):
    with transaction() as con:
        con.executemany(
            "INSERT INTO predicted_ratings"
            "(candidate_id,predicted_rating,save_chance,model,history_size) VALUES(?,?,?,?,25)",
            [
                (library["Alpha"], 5.0, 100.0, MODEL),
                (library["Beta"], 1.0, 0.0, MODEL),
                (library["Gamma"], 3.0, 50.0, MODEL),
            ],
        )
        con.execute("DELETE FROM reads")

    # Empty reads table: leftover predictions must not modify candidates.
    candidates = [{"id": library[name]} for name in ("Alpha", "Beta", "Gamma")]
    llm_scoring.attach_llm_scores(candidates)
    assert candidates == [{"id": library[name]} for name in ("Alpha", "Beta", "Gamma")]

    # Unrated, out-of-range, and excluded reads still count as zero eligible rated reads.
    with transaction() as con:
        con.executemany(
            "INSERT INTO reads(title,author,rating,exclude_from_recommendations,source) "
            "VALUES(?,?,?,?,'test')",
            [
                ("Unrated", "Writer A", None, 0),
                ("Zero Rated", "Writer B", 0, 0),
                ("Over Rated", "Writer C", 6, 0),
                ("Excluded", "Writer D", 5, 1),
            ],
        )
    candidates = [{"id": library[name]} for name in ("Alpha", "Beta", "Gamma")]
    llm_scoring.attach_llm_scores(candidates)
    assert candidates == [{"id": library[name]} for name in ("Alpha", "Beta", "Gamma")]

    # Once an eligible rated read exists, saved predictions apply normally.
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,rating,exclude_from_recommendations,source) "
            "VALUES('Eligible','Writer E',4,0,'test')"
        )
    candidates = [{"id": library[name]} for name in ("Alpha", "Beta", "Gamma")]
    llm_scoring.attach_llm_scores(candidates)
    assert all("llm_adjustment" in item for item in candidates)


def test_reset_profile_history_purges_predictions_rescores_neutrally_and_allows_reimport(library):
    from afterword_engine.database import reset_profile_history

    with transaction() as con:
        con.execute("DELETE FROM reads")
        for index in range(30):
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) VALUES(?,?,?,?,'test')",
                (f"Read {index}", f"Writer {index}", 1 + index % 5, f"2025-01-{index + 1:02d}"),
            )
        con.executemany(
            "INSERT INTO predicted_ratings"
            "(candidate_id,predicted_rating,save_chance,model,history_size) VALUES(?,?,?,?,30)",
            [
                (library["Alpha"], 5.0, 100.0, MODEL),
                (library["Beta"], 1.0, 0.0, MODEL),
                (library["Gamma"], 3.0, 50.0, MODEL),
            ],
        )
        con.execute(
            "INSERT INTO jobs(id,kind,status,attempts,started_at) "
            "VALUES('llm-queued','llm_scores','queued',0,NULL),"
            "('llm-running','llm_scores','running',1,'2026-12-01T00:00:00+00:00')"
        )

    result = reset_profile_history("legacy")
    assert result["reset"] is True
    assert result["reads_removed"] == 30
    assert rows("SELECT * FROM predicted_ratings") == []
    assert rows("SELECT * FROM jobs WHERE kind='llm_scores' AND status IN ('queued','running')") == []

    # Rescoring immediately on an empty library produces neutral scores and no prediction explanations.
    asyncio.run(score_all(embedder=FlatEmbedder()))
    rescored = {r["title"]: r for r in rows("SELECT title,score,explanation FROM candidates")}
    scores = {rescored[name]["score"] for name in ("Alpha", "Beta", "Gamma")}
    assert len(scores) == 1
    for name in ("Alpha", "Beta", "Gamma"):
        explanations = json.loads(rescored[name]["explanation"])
        assert not any("from your reading history" in line for line in explanations)

    # Importing 25 new rated reads after resetting a 30-read history makes all candidates pending.
    with transaction() as con:
        for index in range(25):
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) VALUES(?,?,?,?,'test')",
                (f"New Read {index}", f"New Writer {index}", 1 + index % 5, f"2026-01-{index + 1:02d}"),
            )
    history, _decisions, pending = llm_scoring._load_work(MODEL)
    assert len(history) == 25
    assert {item["id"] for item in pending} == set(library.values())


def test_attach_llm_scores_attaches_component_deltas_and_omits_save_for_saved_books(library):
    with transaction() as con:
        con.execute("UPDATE candidates SET status='saved' WHERE title='Gamma'")
        con.executemany(
            "INSERT INTO predicted_ratings"
            "(candidate_id,predicted_rating,save_chance,model,history_size) VALUES(?,?,?,?,25)",
            [
                (library["Alpha"], 4.7, 15, MODEL),
                (library["Beta"], 2.5, 85, MODEL),
                (library["Gamma"], 3.6, 99, MODEL),
            ],
        )
    candidates = [{"id": library[name]} for name in ("Alpha", "Beta", "Gamma")]
    llm_scoring.attach_llm_scores(candidates)
    alpha, beta, gamma = candidates

    assert alpha["llm_predicted_rating"] == pytest.approx(4.7)
    assert alpha["llm_rating_adjustment"] == 11.0
    assert alpha["llm_save_chance"] == 15.0
    assert alpha["llm_save_adjustment"] == -21.0
    assert alpha["llm_adjustment"] == -10.0

    assert beta["llm_predicted_rating"] == pytest.approx(2.5)
    assert beta["llm_rating_adjustment"] == -11.0
    assert beta["llm_save_chance"] == 85.0
    assert beta["llm_save_adjustment"] == 21.0
    assert beta["llm_adjustment"] == 10.0

    assert gamma["llm_predicted_rating"] == pytest.approx(3.6)
    assert gamma["llm_rating_adjustment"] == 0.0
    assert gamma["llm_adjustment"] == 0.0
    assert "llm_save_chance" not in gamma
    assert "llm_save_adjustment" not in gamma


def test_opposing_rating_and_save_chance_explanations_and_replay_parity(library):
    asyncio.run(score_all(embedder=FlatEmbedder()))
    before_rows = {r["title"]: r for r in rows("SELECT title,score,explanation FROM candidates")}
    before = {title: r["score"] for title, r in before_rows.items()}
    before_exp = {title: json.loads(r["explanation"]) for title, r in before_rows.items()}
    with transaction() as con:
        con.executemany(
            "INSERT INTO predicted_ratings"
            "(candidate_id,predicted_rating,save_chance,model,history_size) VALUES(?,?,?,?,25)",
            [
                (library["Alpha"], 4.7, 15, MODEL),
                (library["Beta"], 2.5, 85, MODEL),
                (library["Gamma"], 3.6, 50, MODEL),
            ],
        )
    asyncio.run(score_all(embedder=FlatEmbedder()))
    after = {r["title"]: r for r in rows("SELECT * FROM candidates")}

    assert after["Alpha"]["score"] == pytest.approx(before["Alpha"] - 10.0, abs=0.11)
    assert after["Beta"]["score"] == pytest.approx(before["Beta"] + 10.0, abs=0.11)
    assert after["Gamma"]["score"] == pytest.approx(before["Gamma"], abs=0.11)

    alpha_exp = json.loads(after["Alpha"]["explanation"])
    assert "Predicted 4.7 of 5 from your reading history" in alpha_exp
    assert "Reduced: unlikely to save (15% chance from past decisions)" in alpha_exp
    assert is_caveat_explanation("Reduced: unlikely to save (15% chance from past decisions)")
    assert "Reduced: predicted 4.7 of 5 from your reading history" not in alpha_exp
    assert alpha_exp.index("Predicted 4.7 of 5 from your reading history") < alpha_exp.index(
        "Reduced: unlikely to save (15% chance from past decisions)"
    )

    beta_exp = json.loads(after["Beta"]["explanation"])
    assert "Likely to save (85% chance from past decisions)" in beta_exp
    assert not is_caveat_explanation("Likely to save (85% chance from past decisions)")
    assert "Reduced: predicted 2.5 of 5 from your reading history" in beta_exp
    assert "Predicted 2.5 of 5 from your reading history" not in beta_exp
    assert beta_exp.index("Likely to save (85% chance from past decisions)") < beta_exp.index(
        "Reduced: predicted 2.5 of 5 from your reading history"
    )

    gamma_exp = json.loads(after["Gamma"]["explanation"])
    assert not any("predicted" in item.casefold() for item in gamma_exp)
    assert not any("to save" in item.casefold() for item in gamma_exp)
    assert gamma_exp == before_exp["Gamma"]

    with connect() as con:
        batch = load_scoring_batch(con, after["Alpha"]["score_batch_id"])
    assert verify_scoring_batch_replay(batch)["matches_archived"] is True


def test_saved_and_imported_books_omit_save_chance_explanation(library):
    with transaction() as con:
        con.execute("UPDATE candidates SET status='saved' WHERE title='Alpha'")
        con.execute("UPDATE candidates SET status='imported' WHERE title='Beta'")
        con.executemany(
            "INSERT INTO predicted_ratings"
            "(candidate_id,predicted_rating,save_chance,model,history_size) VALUES(?,?,?,?,25)",
            [
                (library["Alpha"], 4.6, 10, MODEL),
                (library["Beta"], 2.6, 90, MODEL),
                (library["Gamma"], 3.6, 50, MODEL),
            ],
        )
    asyncio.run(score_all(embedder=FlatEmbedder()))
    after = {r["title"]: json.loads(r["explanation"]) for r in rows("SELECT title,explanation FROM candidates")}

    assert "Predicted 4.6 of 5 from your reading history" in after["Alpha"]
    assert not any("to save" in item.casefold() for item in after["Alpha"])

    assert "Reduced: predicted 2.6 of 5 from your reading history" in after["Beta"]
    assert not any("to save" in item.casefold() for item in after["Beta"])

    assert not any("predicted" in item.casefold() for item in after["Gamma"])
    assert not any("to save" in item.casefold() for item in after["Gamma"])


def test_rank_candidates_legacy_fallback_and_near_zero_deltas():
    reads = [
        {"title": "Read A", "author": "Author A", "rating": 4, "genres": '["Fiction"]'},
    ]
    candidates = [
        {
            "id": 1,
            "title": "Legacy Positive",
            "author": "Writer 1",
            "genres": '["Fiction"]',
            "description": "A complete catalog description for testing.",
            "llm_predicted_rating": 4.2,
            "llm_adjustment": 8.0,
        },
        {
            "id": 2,
            "title": "Legacy Negative",
            "author": "Writer 2",
            "genres": '["Fiction"]',
            "description": "A complete catalog description for testing.",
            "llm_predicted_rating": 2.4,
            "llm_adjustment": -8.0,
        },
        {
            "id": 3,
            "title": "Legacy Neutral",
            "author": "Writer 3",
            "genres": '["Fiction"]',
            "description": "A complete catalog description for testing.",
            "llm_predicted_rating": 3.5,
            "llm_adjustment": 0.0,
        },
        {
            "id": 4,
            "title": "Zero Rating Positive Save",
            "author": "Writer 4",
            "genres": '["Fiction"]',
            "description": "A complete catalog description for testing.",
            "llm_predicted_rating": 3.5,
            "llm_rating_adjustment": 0.0,
            "llm_save_chance": 75.0,
            "llm_save_adjustment": 12.0,
            "llm_adjustment": 12.0,
        },
        {
            "id": 5,
            "title": "Near Zero Components",
            "author": "Writer 5",
            "genres": '["Fiction"]',
            "description": "A complete catalog description for testing.",
            "llm_predicted_rating": 3.5,
            "llm_rating_adjustment": 5e-7,
            "llm_save_chance": 50.0,
            "llm_save_adjustment": -5e-7,
            "llm_adjustment": 0.0,
        },
    ]
    read_vectors = [np.ones(4, dtype=np.float32)]
    candidate_vectors = [np.ones(4, dtype=np.float32) for _ in candidates]
    ranked = {
        item["title"]: item["explanation"]
        for item in rank_candidates(reads, read_vectors, candidates, candidate_vectors)
    }

    assert "Predicted 4.2 of 5 from your reading history" in ranked["Legacy Positive"]
    assert "Reduced: predicted 2.4 of 5 from your reading history" in ranked["Legacy Negative"]
    assert not any("predicted" in item.casefold() for item in ranked["Legacy Neutral"])
    assert not any("reduced: predicted" in item.casefold() for item in ranked["Legacy Neutral"])

    assert "Likely to save (75% chance from past decisions)" in ranked["Zero Rating Positive Save"]
    assert not any("predicted" in item.casefold() for item in ranked["Zero Rating Positive Save"])

    assert not any("predicted" in item.casefold() for item in ranked["Near Zero Components"])
    assert not any("to save" in item.casefold() for item in ranked["Near Zero Components"])


def _run_worker_until_terminal(job_id: str, *, handler=None, timeout: float = 10.0):
    async def _run():
        stop = asyncio.Event()
        task = asyncio.create_task(
            jobs.worker_loop(handler or handle_job, stop, max_concurrency=1)
        )
        deadline = time.monotonic() + timeout
        try:
            while time.monotonic() < deadline:
                current = row("SELECT * FROM jobs WHERE id=?", (job_id,))
                if current and current["status"] in {"complete", "failed"}:
                    return current
                await asyncio.sleep(0.02)
            raise AssertionError(f"Job {job_id} did not finish within {timeout}s")
        finally:
            stop.set()
            await asyncio.wait_for(task, timeout=5.0)

    return asyncio.run(_run())


_REAL_ASYNC_ANTHROPIC = anthropic.AsyncAnthropic


def _sequence_api(outcomes):
    index = {"value": 0}
    timestamps = []

    def respond(request):
        timestamps.append(time.monotonic())
        current = index["value"]
        index["value"] += 1
        outcome = outcomes[min(current, len(outcomes) - 1)]
        if isinstance(outcome, Exception):
            raise outcome
        status, ratings = outcome
        if status != 200:
            return httpx2.Response(
                status, json={"type": "error", "error": {"type": "x", "message": "x"}}
            )
        text = json.dumps(
            {"ratings": [{"n": n, "rating": r, "save": 50} for n, r in ratings]}
        )
        return httpx2.Response(
            200,
            json={
                "id": f"msg_{current}",
                "type": "message",
                "role": "assistant",
                "model": MODEL,
                "stop_reason": "end_turn",
                "stop_sequence": None,
                "content": [{"type": "text", "text": text}],
                "usage": {
                    "input_tokens": 1000,
                    "output_tokens": 1000,
                    "cache_creation_input_tokens": 1000,
                    "cache_read_input_tokens": 1000,
                },
            },
        )

    def factory(**_kwargs):
        return _REAL_ASYNC_ANTHROPIC(
            api_key="test-value",
            max_retries=0,
            http_client=anthropic.DefaultAsyncHttpxClient(
                transport=httpx2.MockTransport(respond)
            ),
        )

    return factory, timestamps


def test_worker_marks_http_401_failed_on_attempt_1_and_refunds_spend(
    library, monkeypatch
):
    monkeypatch.setattr(jobs, "JOB_RETRY_BACKOFF_SECONDS", 0.0)
    factory, timestamps = _sequence_api([(401, [])])
    monkeypatch.setattr(llm_scoring.anthropic, "AsyncAnthropic", factory)

    job_id = jobs.enqueue_job(llm_scoring.JOB_KIND)
    _run_worker_until_terminal(job_id)

    exposed = main.job(job_id)
    assert exposed["status"] == "failed"
    assert exposed["attempts"] == 1
    assert "401" in (exposed["error"] or "")
    assert json.loads(exposed["result"]) == {"scored": 0, "usd": 0.0}
    assert len(timestamps) == 1
    assert spent() == 0.0


def test_worker_marks_connection_error_failed_on_attempt_1_and_keeps_spend(
    library, monkeypatch
):
    monkeypatch.setattr(jobs, "JOB_RETRY_BACKOFF_SECONDS", 0.0)
    factory, timestamps = _sequence_api([httpx2.ConnectError("connection dropped")])
    monkeypatch.setattr(llm_scoring.anthropic, "AsyncAnthropic", factory)

    job_id = jobs.enqueue_job(llm_scoring.JOB_KIND)
    _run_worker_until_terminal(job_id)

    exposed = main.job(job_id)
    assert exposed["status"] == "failed"
    assert exposed["attempts"] == 1
    assert "connection error" in (exposed["error"] or "").lower()
    assert len(timestamps) == 1
    assert spent() > 0.0


def test_worker_retries_transient_http_529_and_completes_on_recovery(
    library, monkeypatch
):
    monkeypatch.setattr(jobs, "JOB_RETRY_BACKOFF_SECONDS", 0.0)
    factory, timestamps = _sequence_api(
        [(529, []), (200, [(1, 4.5), (2, 3.5), (3, 2.5)])]
    )
    monkeypatch.setattr(llm_scoring.anthropic, "AsyncAnthropic", factory)

    job_id = jobs.enqueue_job(llm_scoring.JOB_KIND)
    _run_worker_until_terminal(job_id)

    exposed = main.job(job_id)
    assert exposed["status"] == "complete"
    assert exposed["attempts"] == 2
    assert exposed["error"] is None
    assert json.loads(exposed["result"])["scored"] == 3
    assert len(timestamps) == 2


def test_worker_exhausts_http_529_after_partial_batch_preserves_result_and_bypasses_throttle(
    library, monkeypatch
):
    monkeypatch.setattr(jobs, "JOB_RETRY_BACKOFF_SECONDS", 0.0)
    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE url='builtin://upcoming'"
        ).fetchone()[0]
        for index in range(102):
            name = f"Extra {index}"
            cursor = con.execute(
                "INSERT INTO candidates(title,author,description,genres,status,normalized_key,source_id) "
                "VALUES(?,?,?,?,'recommended',?,?)",
                (name, f"{name} Author", "A description.", '["Fiction"]', name, source_id),
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.85 "
                "WHERE candidate_id=?",
                (cursor.lastrowid,),
            )

    batch_one = [(n, 4.0) for n in range(1, 101)]
    factory, timestamps = _sequence_api(
        [(200, batch_one), (529, []), (529, []), (529, [])]
    )
    monkeypatch.setattr(llm_scoring.anthropic, "AsyncAnthropic", factory)

    async def llm_only_handler(kind: str):
        if kind == llm_scoring.JOB_KIND:
            return await llm_scoring.refresh_llm_scores()
        return {"skipped": True}

    job_id = jobs.enqueue_job(llm_scoring.JOB_KIND)
    _run_worker_until_terminal(job_id, handler=llm_only_handler)

    exposed = main.job(job_id)
    assert exposed["status"] == "failed"
    assert exposed["attempts"] == jobs.JOB_MAX_ATTEMPTS
    assert "529" in (exposed["error"] or "")
    partial = json.loads(exposed["result"])
    assert partial["scored"] == 100
    assert partial["usd"] > 0
    assert partial["score_job_id"]
    # Batch 1 succeeded once, then batch 2 was attempted on all JOB_MAX_ATTEMPTS attempts.
    assert len(timestamps) == 1 + jobs.JOB_MAX_ATTEMPTS

    # Remaining 5 books bypass the 7-day small-run throttle because latest llm_scores failed.
    followup_id = llm_scoring.queue_llm_scoring_if_needed()
    assert followup_id is not None

    followup_factory, _ = _sequence_api([(200, [(n, 3.5) for n in range(1, 6)])])
    monkeypatch.setattr(llm_scoring.anthropic, "AsyncAnthropic", followup_factory)
    _run_worker_until_terminal(followup_id, handler=llm_only_handler)

    followup = main.job(followup_id)
    assert followup["status"] == "complete"
    assert followup["error"] is None
    assert json.loads(followup["result"])["scored"] == 5

    # Once a clean complete run finishes, a single new book is throttled again.
    with transaction() as con:
        con.execute(
            "INSERT INTO candidates(title,author,status,normalized_key) "
            "VALUES('Later Book','Later Author','recommended','later-book')"
        )
    assert llm_scoring.queue_llm_scoring_if_needed() is None


def test_worker_retry_backoff_prevents_immediate_spin_loop(library, monkeypatch):
    monkeypatch.setattr(jobs, "JOB_RETRY_BACKOFF_SECONDS", 0.2)
    factory, timestamps = _sequence_api(
        [(529, []), (200, [(1, 4.5), (2, 3.5), (3, 2.5)])]
    )
    monkeypatch.setattr(llm_scoring.anthropic, "AsyncAnthropic", factory)

    job_id = jobs.enqueue_job(llm_scoring.JOB_KIND)
    _run_worker_until_terminal(job_id)

    exposed = main.job(job_id)
    assert exposed["status"] == "complete"
    assert exposed["attempts"] == 2
    assert len(timestamps) == 2
    assert timestamps[1] - timestamps[0] >= 0.18


@pytest.mark.parametrize(
    "mode",
    ["not_configured", "nothing_to_score", "monthly_budget_reached"],
)
def test_worker_clean_skips_complete_without_error(library, monkeypatch, mode):
    if mode == "not_configured":
        monkeypatch.setattr(settings, "anthropic_api_key", "")
    elif mode == "nothing_to_score":
        with transaction() as con:
            con.execute("DELETE FROM candidates")
    elif mode == "monthly_budget_reached":
        monkeypatch.setattr(settings, "llm_scoring_monthly_budget_usd", 0.01)

    job_id = jobs.enqueue_job(llm_scoring.JOB_KIND)
    _run_worker_until_terminal(job_id)

    exposed = main.job(job_id)
    assert exposed["status"] == "complete"
    assert exposed["error"] is None
    assert json.loads(exposed["result"])["skipped"] == mode
