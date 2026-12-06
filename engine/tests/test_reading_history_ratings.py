import asyncio
from datetime import UTC, datetime, timedelta
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from auth_helpers import authenticated_headers

from afterword_engine import profiles
from afterword_engine.associations import Association, run_association_provider, select_seed_reads
from afterword_engine.config import settings
from afterword_engine.database import initialize, row, rows, transaction
from afterword_engine.identity import read_metadata_identity_hash
from afterword_engine.interaction_personalization import load_interaction_events
from afterword_engine.llm_reranker import build_rerank_prompt
from afterword_engine.main import app, recommendation_list, tracked_recommendations
from afterword_engine.scoring import score_all
from afterword_engine.tenancy import profile_scope


@pytest.fixture()
def database(tmp_path: Path):
    settings.db = str(tmp_path / "ratings.db")
    initialize()
    return settings.db


def test_inline_rating_set_change_clear_and_validation(database):
    headers = authenticated_headers()
    client = TestClient(app, headers=headers)
    with transaction() as con:
        read_id = con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source) "
            "VALUES('Station Eleven','Emily St. John Mandel',NULL,'2026-08-14','manual')"
        ).lastrowid

    history_resp = client.get("/api/reading-history")
    assert history_resp.status_code == 200
    station = next(item for item in history_resp.json() if item["id"] == read_id)
    assert station["rating"] is None

    # Set whole-star rating 5 on an unrated read
    put_resp = client.put(f"/api/reading-history/{read_id}", json={"rating": 5})
    assert put_resp.status_code == 200
    body = put_resp.json()
    assert body["id"] == read_id
    assert body["rating"] == 5
    assert body["read_at"] == "2026-08-14"
    assert body["job_id"]

    # Change rating via PUT from 5 -> 3 -> 1
    mid_resp = client.put(f"/api/reading-history/{read_id}", json={"rating": "3"})
    assert mid_resp.status_code == 200
    assert mid_resp.json()["rating"] == 3

    low_resp = client.put(f"/api/reading-history/{read_id}", json={"rating": 1})
    assert low_resp.status_code == 200
    assert low_resp.json()["rating"] == 1

    # Missing rating key returns 422 instead of silently clearing the stored rating
    missing_key = client.put(f"/api/reading-history/{read_id}", json={})
    assert missing_key.status_code == 422
    assert row("SELECT rating FROM reads WHERE id=?", (read_id,))["rating"] == 1

    missing_key_extra = client.put(f"/api/reading-history/{read_id}", json={"unrelated": 5})
    assert missing_key_extra.status_code == 422
    assert row("SELECT rating FROM reads WHERE id=?", (read_id,))["rating"] == 1

    # Overview history reflects the updated rating
    overview = client.get("/api/overview").json()
    recent_match = next(item for item in overview["history"] if item["id"] == read_id)
    assert recent_match["rating"] == 1

    # Clear rating back to Unrated via explicit null
    clear_resp = client.put(f"/api/reading-history/{read_id}", json={"rating": None})
    assert clear_resp.status_code == 200
    assert clear_resp.json()["rating"] is None
    assert row("SELECT rating FROM reads WHERE id=?", (read_id,))["rating"] is None

    # Quarter-star ratings (0.25 to 5.0) are accepted, preserving exact quarters and integer canonicalization
    for quarter_in, expected_out in [(0.25, 0.25), (0.5, 0.5), (3.75, 3.75), ("4.5", 4.5), (4.0, 4)]:
        q_resp = client.put(f"/api/reading-history/{read_id}", json={"rating": quarter_in})
        assert q_resp.status_code == 200
        assert q_resp.json()["rating"] == expected_out

    # Empty or whitespace-only strings are rejected with 400 (never silently clearing)
    assert client.put(f"/api/reading-history/{read_id}", json={"rating": 4}).status_code == 200
    for blank in ("", "   "):
        empty_resp = client.put(f"/api/reading-history/{read_id}", json={"rating": blank})
        assert empty_resp.status_code == 400
        assert row("SELECT rating FROM reads WHERE id=?", (read_id,))["rating"] == 4

    # Reject invalid ratings (0, out-of-range, non-quarter fractions, booleans, malformed) and missing IDs
    for invalid in [0, 0.0, 0.1, -0.25, -1, 5.25, 6, 3.3, 3.125, True, False, "0", "6", "3.3", "1e0", "five", [], {}]:
        bad = client.put(f"/api/reading-history/{read_id}", json={"rating": invalid})
        assert bad.status_code == 422, f"Expected 422 for {invalid!r}, got {bad.status_code}"

    assert client.put("/api/reading-history/999999", json={"rating": 4}).status_code == 404
    assert client.put("/api/reading-history/0", json={"rating": 4}).status_code == 404


def test_public_v1_reading_history_rating_authentication_and_profile_isolation(database):
    headers = authenticated_headers()
    client = TestClient(app, headers=headers)
    with transaction() as con:
        read_id = con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source) "
            "VALUES('The Spear Cuts Through Water','Simon Jimenez',NULL,'2026-09-01','manual')"
        ).lastrowid
    token_resp = client.post(
        "/api/settings/api-tokens", json={"name": "rating-cli", "scope": "read_write"}
    )
    assert token_resp.status_code == 200
    raw_token = token_resp.json()["token"]

    # Unauthenticated v1 calls fail with 401
    anon_client = TestClient(app)
    unauth_get = anon_client.get("/api/v1/reading-history")
    assert unauth_get.status_code == 401
    assert unauth_get.headers.get("www-authenticate") == "Bearer"

    unauth_put = anon_client.put(f"/api/v1/reading-history/{read_id}", json={"rating": 5})
    assert unauth_put.status_code == 401

    # Authenticated v1 client can list, rate, and clear ratings
    v1_headers = {"Authorization": f"Bearer {raw_token}"}
    v1_client = TestClient(app, headers=v1_headers)
    root_meta = v1_client.get("/api/v1").json()
    assert "reading_history" in root_meta["endpoints"]
    assert "reading_history_rating" in root_meta["endpoints"]

    listed = v1_client.get("/api/v1/reading-history")
    assert listed.status_code == 200
    assert any(item["id"] == read_id and item["rating"] is None for item in listed.json())

    rated = v1_client.put(f"/api/v1/reading-history/{read_id}", json={"rating": 4})
    assert rated.status_code == 200
    assert rated.json()["rating"] == 4

    assert v1_client.put(f"/api/v1/reading-history/{read_id}", json={}).status_code == 422
    assert v1_client.put(f"/api/v1/reading-history/{read_id}", json={"rating": ""}).status_code == 400
    assert row("SELECT rating FROM reads WHERE id=?", (read_id,))["rating"] == 4

    cleared = v1_client.put(f"/api/v1/reading-history/{read_id}", json={"rating": None})
    assert cleared.status_code == 200
    assert cleared.json()["rating"] is None

    # Another profile's token cannot access or mutate this profile's read entry
    other_account = profiles.create_account(
        "second-reader", "second-reader-password-long", role="user"
    )
    with profile_scope(other_account["profile_id"]):
        initialize()
    other_token = profiles.create_profile_api_token(
        other_account["profile_id"], "other-cli", scope="read_write"
    )["token"]
    other_client = TestClient(app, headers={"Authorization": f"Bearer {other_token}"})
    not_found = other_client.put(f"/api/v1/reading-history/{read_id}", json={"rating": 5})
    assert not_found.status_code == 404


def test_rating_edits_drive_scoring_associations_llm_prompts_and_preserve_read_exclusion(database):
    headers = authenticated_headers()
    with transaction() as con:
        con.execute("DELETE FROM reads")
        con.execute("DELETE FROM candidates")
        source_id = con.execute("SELECT id FROM sources WHERE is_default=1 LIMIT 1").fetchone()[0]

        def insert_candidate(title: str, author: str, genres: str, description: str, status: str = "recommended") -> int:
            cid = con.execute(
                "INSERT INTO candidates(title,author,genres,description,score,status,source_id,normalized_key) "
                "VALUES(?,?,?,?,50,?,?,?)",
                (title, author, genres, description, status, source_id, f"{title.casefold()}::{author.casefold()}"),
            ).lastrowid
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.95,metadata_confidence=1.0 "
                "WHERE candidate_id=?",
                (cid,),
            )
            return int(cid)

        shortlisted_id = insert_candidate(
            "Oceanic Memory Archive",
            "Clara Vance",
            '[" literary science fiction ", "archival mystery"]',
            "An archivist reconstructs vanishing island memories across flooded libraries.",
            status="saved",
        )
        matching_candidate_id = insert_candidate(
            "Tidewater Cartography",
            "Clara Vance",
            '["literary science fiction", "archival mystery"]',
            "Flooded island libraries and memory archives chart a submerged coast.",
            status="recommended",
        )
        unrelated_candidate_id = insert_candidate(
            "Cast Iron Weeknight Grilling",
            "burnett cole",
            '["cooking", "barbecue"]',
            " Backyard grilling recipes for cast iron skillets and marinades.",
            status="recommended",
        )

    client = TestClient(app, headers=headers)
    # Mark shortlisted book as Read WITHOUT a rating
    mark_resp = client.post(f"/api/recommendations/{shortlisted_id}/read", json={})
    assert mark_resp.status_code == 200
    read_id = row("SELECT id FROM reads WHERE title='Oceanic Memory Archive'")["id"]

    # Unrated read is excluded from recommendations, association seeds, and LLM rated prompt lists
    visible_titles = [item["title"] for item in recommendation_list()]
    assert "Oceanic Memory Archive" not in visible_titles

    assert len(select_seed_reads(rows("SELECT * FROM reads"))) == 0
    prompt_unrated = build_rerank_prompt(
        rows("SELECT title, author, rating FROM reads ORDER BY id"),
        [{"id": matching_candidate_id, "title": "Tidewater Cartography", "author": "Clara Vance", "score": 50}],
    )
    unrated_payload = json.loads(prompt_unrated[1]["content"])
    assert unrated_payload["rated_reads_liked"] == []
    assert unrated_payload["rated_reads_disliked"] == []

    asyncio.run(score_all())
    unrated_match_score = row("SELECT score FROM candidates WHERE id=?", (matching_candidate_id,))["score"]

    # Rate 5 stars inline -> joins scoring, association seeds, and LLM liked prompt
    rate_high = client.put(f"/api/reading-history/{read_id}", json={"rating": 5})
    assert rate_high.status_code == 200
    asyncio.run(score_all())

    high_match = row("SELECT score,explanation FROM candidates WHERE id=?", (matching_candidate_id,))
    unrelated_match = row("SELECT score FROM candidates WHERE id=?", (unrelated_candidate_id,))
    assert high_match["score"] > unrated_match_score
    assert high_match["score"] > unrelated_match["score"]
    assert "You rated a book by this author highly" in high_match["explanation"]

    seeds = select_seed_reads(rows("SELECT * FROM reads"))
    assert [seed["title"] for seed in seeds] == ["Oceanic Memory Archive"]

    prompt_high = build_rerank_prompt(
        rows("SELECT title, author, rating FROM reads ORDER BY id"),
        [{"id": matching_candidate_id, "title": "Tidewater Cartography", "author": "Clara Vance", "score": high_match["score"]}],
    )
    high_payload = json.loads(prompt_high[1]["content"])
    assert [b["title"] for b in high_payload["rated_reads_liked"]] == ["Oceanic Memory Archive"]
    assert high_payload["rated_reads_disliked"] == []

    # Change rating to 1 star -> leaves association seeds, joins disliked signals
    rate_low = client.put(f"/api/reading-history/{read_id}", json={"rating": 1})
    assert rate_low.status_code == 200
    assert select_seed_reads(rows("SELECT * FROM reads")) == []

    asyncio.run(score_all())
    low_match_score = row("SELECT score FROM candidates WHERE id=?", (matching_candidate_id,))["score"]
    assert low_match_score < high_match["score"]

    prompt_low = build_rerank_prompt(
        rows("SELECT title, author, rating FROM reads ORDER BY id"),
        [{"id": matching_candidate_id, "title": "Tidewater Cartography", "author": "Clara Vance", "score": low_match_score}],
    )
    low_payload = json.loads(prompt_low[1]["content"])
    assert low_payload["rated_reads_liked"] == []
    assert [b["title"] for b in low_payload["rated_reads_disliked"]] == ["Oceanic Memory Archive"]

    # Clear rating back to Unrated -> stays Read and excluded from recommendations & association outputs
    clear_resp = client.put(f"/api/reading-history/{read_id}", json={"rating": None})
    assert clear_resp.status_code == 200
    assert row("SELECT rating FROM reads WHERE id=?", (read_id,))["rating"] is None
    assert select_seed_reads(rows("SELECT * FROM reads")) == []

    asyncio.run(score_all())
    visible_after_clear = [item["title"] for item in recommendation_list()]
    assert "Oceanic Memory Archive" not in visible_after_clear

    # Even if another 5-star seed proposes the cleared read via an association provider, it remains excluded
    with transaction() as con:
        anchor_id = con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source,openlibrary_work_id) "
            "VALUES('Anchor Seed Book','Clara Vance',5,'2026-09-02','manual','/works/OL999W')"
        ).lastrowid

    class StubAssociationProvider:
        provider = "openlibrary_lists"

        async def collect(self, _reads):
            return [
                Association(
                    provider=self.provider,
                    seed_read_id=int(anchor_id),
                    external_id="/works/OL111W",
                    title="Oceanic Memory Archive",
                    author="Clara Vance",
                    source_url="https://openlibrary.org/works/OL111W",
                ),
                Association(
                    provider=self.provider,
                    seed_read_id=int(anchor_id),
                    external_id="/works/OL222W",
                    title="Brand New Archipelago",
                    author="Clara Vance",
                    source_url="https://openlibrary.org/works/OL222W",
                ),
            ]

    assoc_result = asyncio.run(
        run_association_provider(StubAssociationProvider(), rows("SELECT * FROM reads"))
    )
    assert assoc_result.seeds == 1
    assert assoc_result.persisted == 2
    with transaction() as con:
        con.execute(
            "UPDATE sources SET enabled=1 WHERE url='association://openlibrary_lists'"
        )
        con.execute(
            "UPDATE candidates SET status='recommended' WHERE title IN ('Oceanic Memory Archive','Brand New Archipelago')"
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',metadata_confidence=1.0 "
            "WHERE candidate_id IN (SELECT id FROM candidates WHERE title IN ('Oceanic Memory Archive','Brand New Archipelago'))"
        )
    assert "Brand New Archipelago" in [item["title"] for item in recommendation_list()]
    assert "Oceanic Memory Archive" not in [item["title"] for item in recommendation_list()]


def test_rating_edits_synchronize_attributed_outcomes_telemetry_and_evidence(database):
    headers = authenticated_headers()
    recs, _run_id = tracked_recommendations(limit=5)
    assert recs
    exposed_candidate = recs[0]
    candidate_id = int(exposed_candidate["id"])

    # Make sure impression timestamp strictly precedes manual read completion
    with transaction() as con:
        con.execute(
            "UPDATE recommendation_impressions SET presented_at='2026-01-01T00:00:00+00:00' "
            "WHERE candidate_id=?",
            (candidate_id,),
        )

    client = TestClient(app, headers=headers)
    # 1. Mark exposed recommendation as Read without a rating -> completed_unrated
    mark_resp = client.post(f"/api/recommendations/{candidate_id}/read", json={})
    assert mark_resp.status_code == 200
    read_row = row(
        "SELECT id FROM reads WHERE title=? AND author=?",
        (exposed_candidate["title"], exposed_candidate["author"]),
    )
    read_id = int(read_row["id"])

    outcome = row("SELECT * FROM recommendation_outcomes WHERE read_id=?", (read_id,))
    assert outcome["label_kind"] == "completed_unrated"
    assert outcome["label"] == pytest.approx(0.75)
    assert outcome["confidence"] == pytest.approx(0.4)

    # 2. Rate 5 stars -> rating_positive (1.0, confidence 1.0)
    assert client.put(f"/api/reading-history/{read_id}", json={"rating": 5}).status_code == 200
    outcome = row("SELECT * FROM recommendation_outcomes WHERE read_id=?", (read_id,))
    assert outcome["label_kind"] == "rating_positive"
    assert outcome["label"] == pytest.approx(1.0)
    assert outcome["confidence"] == pytest.approx(1.0)
    ev = row("SELECT value FROM recommendation_events WHERE id=?", (outcome["event_id"],))
    assert ev["value"] == pytest.approx(5.0)
    with transaction() as con:
        events = load_interaction_events(con)
    assert any(int(e["candidate_id"]) == candidate_id and e["value"] == pytest.approx(5.0) for e in events)

    # 3. Rate 3 stars -> rating_neutral (0.5, confidence 0.25)
    assert client.put(f"/api/reading-history/{read_id}", json={"rating": 3}).status_code == 200
    outcome = row("SELECT * FROM recommendation_outcomes WHERE read_id=?", (read_id,))
    assert outcome["label_kind"] == "rating_neutral"
    assert outcome["label"] == pytest.approx(0.5)
    assert outcome["confidence"] == pytest.approx(0.25)
    assert row("SELECT value FROM recommendation_events WHERE id=?", (outcome["event_id"],))["value"] == pytest.approx(3.0)

    # 4. Rate 2 stars -> rating_negative (0.0, confidence 1.0)
    assert client.put(f"/api/reading-history/{read_id}", json={"rating": 2}).status_code == 200
    outcome = row("SELECT * FROM recommendation_outcomes WHERE read_id=?", (read_id,))
    assert outcome["label_kind"] == "rating_negative"
    assert outcome["label"] == pytest.approx(0.0)
    assert outcome["confidence"] == pytest.approx(1.0)
    assert row("SELECT value FROM recommendation_events WHERE id=?", (outcome["event_id"],))["value"] == pytest.approx(2.0)

    # 5. Clear rating -> restores completed_unrated (0.75, confidence 0.4)
    assert client.put(f"/api/reading-history/{read_id}", json={"rating": None}).status_code == 200
    outcome = row("SELECT * FROM recommendation_outcomes WHERE read_id=?", (read_id,))
    assert outcome["label_kind"] == "completed_unrated"
    assert outcome["label"] == pytest.approx(0.75)
    assert outcome["confidence"] == pytest.approx(0.4)
    assert row("SELECT value FROM recommendation_events WHERE id=?", (outcome["event_id"],))["value"] is None

    # Decision evidence archive recorded immutable revisions for each state transition
    evidence_outcomes = rows(
        "SELECT label_kind FROM recommendation_evidence_outcomes "
        "WHERE candidate_id=? ORDER BY event_revision",
        (candidate_id,),
    )
    assert [item["label_kind"] for item in evidence_outcomes] == [
        "completed_unrated",
        "rating_positive",
        "rating_neutral",
        "rating_negative",
        "completed_unrated",
    ]


def test_unrated_csv_reimports_preserve_inline_ratings_and_attributed_outcomes(database):
    from afterword_engine.ingestion import import_csv, import_goodreads_csv

    headers = authenticated_headers()
    recs, _run_id = tracked_recommendations(limit=5)
    assert recs
    exposed_candidate = recs[0]
    candidate_id = int(exposed_candidate["id"])

    with transaction() as con:
        con.execute(
            "UPDATE recommendation_impressions SET presented_at='2025-01-01T00:00:00+00:00' "
            "WHERE candidate_id=?",
            (candidate_id,),
        )

    client = TestClient(app, headers=headers)
    mark_resp = client.post(f"/api/recommendations/{candidate_id}/read", json={})
    assert mark_resp.status_code == 200
    read_id = int(
        row(
            "SELECT id FROM reads WHERE title=? AND author=?",
            (exposed_candidate["title"], exposed_candidate["author"]),
        )["id"]
    )

    assert client.put(f"/api/reading-history/{read_id}", json={"rating": 5}).status_code == 200
    assert row("SELECT label_kind FROM recommendation_outcomes WHERE read_id=?", (read_id,))[
        "label_kind"
    ] == "rating_positive"

    gr_csv = (
        "Title,Author,Additional Authors,My Rating,Date Read,Exclusive Shelf\n"
        f'"{exposed_candidate["title"]}","{exposed_candidate["author"]}",Coauthor Credit,0,2025/06/15,read\n'
    ).encode("utf-8")
    assert import_goodreads_csv(gr_csv) == 1

    sg_csv = (
        "Title,Authors,Read Status,Last Date Read,Star Rating\n"
        f'"{exposed_candidate["title"]} (Unabridged)","{exposed_candidate["author"]}",read,2025/06/15,\n'
    ).encode("utf-8")
    assert import_csv(sg_csv) == {"imported": 1, "source": "storygraph_csv"}

    preserved_read = row(
        "SELECT id, rating, additional_authors, read_at FROM reads WHERE id=?",
        (read_id,),
    )
    assert preserved_read == {
        "id": read_id,
        "rating": 5.0,
        "additional_authors": "Coauthor Credit",
        "read_at": "2025/06/15",
    }
    assert row("SELECT COUNT(*) count FROM reads")["count"] == 1

    outcome = row("SELECT * FROM recommendation_outcomes WHERE read_id=?", (read_id,))
    assert outcome["label_kind"] == "rating_positive"
    assert outcome["label"] == pytest.approx(1.0)
    assert outcome["confidence"] == pytest.approx(1.0)


def test_rerating_succeeds_when_existing_read_event_has_run_id_without_live_impression(database):
    headers = authenticated_headers()
    recs, run_id = tracked_recommendations(limit=5)
    assert recs and run_id
    exposed_candidate = recs[0]
    candidate_id = int(exposed_candidate["id"])

    with transaction() as con:
        con.execute(
            "UPDATE recommendation_impressions SET presented_at='2026-01-01T00:00:00+00:00' "
            "WHERE candidate_id=?",
            (candidate_id,),
        )

    client = TestClient(app, headers=headers)
    mark_resp = client.post(f"/api/recommendations/{candidate_id}/read", json={"rating": 4})
    assert mark_resp.status_code == 200
    read_id = int(
        row(
            "SELECT id FROM reads WHERE title=? AND author=?",
            (exposed_candidate["title"], exposed_candidate["author"]),
        )["id"]
    )

    # Remove the impression row while recommendation_runs (and thus recommendation_events.run_id)
    # remains populated, so _run_impression(con, run_id, candidate_id) returns None.
    with transaction() as con:
        con.execute(
            "DELETE FROM recommendation_impressions WHERE run_id=? AND candidate_id=?",
            (run_id, candidate_id),
        )
    stored_event = row(
        "SELECT id, run_id, value FROM recommendation_events WHERE event_key=?",
        (f"manual-read:{candidate_id}:{read_id:08d}",),
    )
    assert stored_event["run_id"] == run_id
    assert stored_event["value"] == pytest.approx(4.0)

    # Re-rating and clearing must succeed (200) and update both reads.rating and recommendation_events.value
    for expected in (5, 2, None, 3):
        resp = client.put(f"/api/reading-history/{read_id}", json={"rating": expected})
        assert resp.status_code == 200, resp.text
        assert resp.json()["rating"] == expected
        assert row("SELECT rating FROM reads WHERE id=?", (read_id,))["rating"] == expected
        ev_after = row("SELECT run_id, value FROM recommendation_events WHERE id=?", (stored_event["id"],))
        assert ev_after["run_id"] == run_id
        if expected is None:
            assert ev_after["value"] is None
        else:
            assert ev_after["value"] == pytest.approx(float(expected))


def test_rapid_rating_edits_coalesce_and_running_score_queues_single_followup(database):
    headers = authenticated_headers()
    with transaction() as con:
        read_a = con.execute(
            "INSERT INTO reads(title,author,rating,source) VALUES('Book A','Author A',NULL,'manual')"
        ).lastrowid
        read_b = con.execute(
            "INSERT INTO reads(title,author,rating,source) VALUES('Book B','Author B',4,'manual')"
        ).lastrowid
        con.execute("DELETE FROM jobs")

    client = TestClient(app, headers=headers)
    # Four rapid edits coalesce into one queued score job
    j1 = client.put(f"/api/reading-history/{read_a}", json={"rating": 5}).json()["job_id"]
    j2 = client.put(f"/api/reading-history/{read_b}", json={"rating": 2}).json()["job_id"]
    j3 = client.put(f"/api/reading-history/{read_a}", json={"rating": 4}).json()["job_id"]
    j4 = client.put(f"/api/reading-history/{read_b}", json={"rating": None}).json()["job_id"]

    assert j1 == j2 == j3 == j4
    score_jobs = rows("SELECT id,status FROM jobs WHERE kind='score'")
    assert len(score_jobs) == 1
    assert score_jobs[0]["status"] == "queued"

    # Simulate the worker picking up j1 (running) while more rating edits arrive
    with transaction() as con:
        con.execute("UPDATE jobs SET status='running' WHERE id=?", (j1,))

    f1 = client.put(f"/api/reading-history/{read_a}", json={"rating": 1}).json()["job_id"]
    f2 = client.put(f"/api/reading-history/{read_b}", json={"rating": 5}).json()["job_id"]

    assert f1 != j1
    assert f1 == f2
    active_score_jobs = rows("SELECT id,status FROM jobs WHERE kind='score' ORDER BY status")
    assert {(item["id"], item["status"]) for item in active_score_jobs} == {
        (j1, "running"),
        (f1, "queued"),
    }


def test_rating_edits_preserve_cached_metadata_and_embeddings_without_lookup_jobs(database):
    headers = authenticated_headers()
    checked_at = datetime.now(UTC).isoformat()
    client = TestClient(app, headers=headers)
    with transaction() as con:
        con.execute("DELETE FROM jobs")
        read_id = con.execute(
            "INSERT INTO reads(title,author,rating,read_at,isbn,source,openlibrary_work_id,"
            "openlibrary_lookup_attempted_at) "
            "VALUES('Piranesi Archive Edition','Susanna Clarke',4,'2026-06-01','9781635575637',"
            "'goodreads_csv','/works/OL20899838W',?)",
            (checked_at,),
        ).lastrowid
        read_record = dict(con.execute("SELECT * FROM reads WHERE id=?", (read_id,)).fetchone())
        identity_hash = read_metadata_identity_hash(read_record)
        con.execute(
            "INSERT INTO read_metadata("
            "read_id,verified_work_id,identity_provider,identity_provider_id,"
            "identity_hash,description,genres,cover_url,release_date,metadata_checked_at"
            ") VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                read_id,
                "/works/OL20899838W",
                "openlibrary",
                "/works/OL20899838W",
                identity_hash,
                "A house of infinite halls and tides.",
                '["Fantasy", "Mystery"]',
                "https://covers.openlibrary.org/b/id/10310443-L.jpg",
                "2020-09-15",
                checked_at,
            ),
        )
        con.execute(
            "INSERT INTO metadata_field_provenance("
            "entity_type,entity_id,field,provider,provider_id,confidence,source_payload,verified_at"
            ") VALUES('read',?,'description','openlibrary','/works/OL20899838W',0.95,?,?)",
            (read_id, '{"description":"A house of infinite halls and tides."}', checked_at),
        )

    asyncio.run(score_all())
    embedding_before = row(
        "SELECT content_hash,vector FROM embeddings WHERE entity_type='read' AND entity_id=?",
        (read_id,),
    )
    assert embedding_before is not None

    with transaction() as con:
        con.execute("DELETE FROM jobs")

    for next_rating in (5, 2, None, 4):
        resp = client.put(f"/api/reading-history/{read_id}", json={"rating": next_rating})
        assert resp.status_code == 200

    # Reading history profile scores recalculate live without reload
    scores_resp = client.get("/api/reading-history/scores?offset=0&limit=20")
    assert scores_resp.status_code == 200
    assert any(item["id"] == read_id and item["algorithm_score"] is not None for item in scores_resp.json())

    lookup_jobs = rows(
        "SELECT kind FROM jobs WHERE kind IN ('read_metadata','read_work_identities')"
    )
    assert lookup_jobs == []

    updated_read = row("SELECT * FROM reads WHERE id=?", (read_id,))
    assert updated_read["isbn"] == "9781635575637"
    assert updated_read["openlibrary_work_id"] == "/works/OL20899838W"
    assert read_metadata_identity_hash(updated_read) == identity_hash

    meta_after = row("SELECT * FROM read_metadata WHERE read_id=?", (read_id,))
    assert meta_after is not None
    assert meta_after["verified_work_id"] == "/works/OL20899838W"
    assert meta_after["identity_hash"] == identity_hash
    assert meta_after["metadata_checked_at"] == checked_at
    provenance_after = row(
        "SELECT * FROM metadata_field_provenance WHERE entity_type='read' AND entity_id=?",
        (read_id,),
    )
    assert provenance_after is not None

    embedding_after = row(
        "SELECT content_hash,vector FROM embeddings WHERE entity_type='read' AND entity_id=?",
        (read_id,),
    )
    assert embedding_after["content_hash"] == embedding_before["content_hash"]
    assert embedding_after["vector"] == embedding_before["vector"]

    lookup_jobs = rows(
        "SELECT kind FROM jobs WHERE kind IN ('read_metadata','read_work_identities')"
    )
    assert lookup_jobs == []


def test_inline_rating_sets_rated_at_preserves_across_date_edits_and_keeps_base_ranker_curve(
    database,
):
    from afterword_engine.interaction_personalization import _latest_observations
    from afterword_engine.learning import attribute_read_outcomes
    from afterword_engine.ranking import _RECENCY_TIMESCALE_YEARS, rank_candidates

    assert _RECENCY_TIMESCALE_YEARS == 8

    headers = authenticated_headers()
    client = TestClient(app, headers=headers)
    now_utc = datetime.now(UTC)
    today_iso = now_utc.date().isoformat()
    same_day_iso = (now_utc.date() - timedelta(days=1)).isoformat()
    afternoon_iso = f"{same_day_iso}T14:00:00Z"

    with transaction() as con:
        source_id = con.execute("SELECT id FROM sources LIMIT 1").fetchone()[0]
        con.execute("UPDATE sources SET enabled=1 WHERE id=?", (source_id,))
        cand_2017 = con.execute(
            "INSERT INTO candidates(title,author,score,status,source_id,normalized_key,genres) "
            "VALUES('Solar Archive 2017','Archive Author',60.0,'read',?,'solar-2017','[\"Solar myth\"]')",
            (source_id,),
        ).lastrowid
        cand_2018 = con.execute(
            "INSERT INTO candidates(title,author,score,status,source_id,normalized_key,genres) "
            "VALUES('Lunar Archive 2018','Archive Author',60.0,'read',?,'lunar-2018','[\"Solar myth\"]')",
            (source_id,),
        ).lastrowid
        cand_sameday = con.execute(
            "INSERT INTO candidates(title,author,score,status,source_id,normalized_key,genres) "
            "VALUES('Same Day Regret','Regret Author',60.0,'saved',?,'same-day-regret','[\"Dark thriller\"]')",
            (source_id,),
        ).lastrowid
        con.execute(
            "INSERT INTO recommendation_events(candidate_id,event_type,source,occurred_at,event_key) "
            "VALUES(?,'save','feedback',?,?)",
            (cand_sameday, afternoon_iso, f"save:{cand_sameday}"),
        )

        read_2017 = con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source) "
            "VALUES('Solar Archive 2017','Archive Author',NULL,'2017-01-01','goodreads_csv')"
        ).lastrowid
        read_2018 = con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source) "
            "VALUES('Lunar Archive 2018','Archive Author',NULL,'2018-06-01','goodreads_csv')"
        ).lastrowid
        read_sameday = con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source) "
            "VALUES('Same Day Regret','Regret Author',NULL,?,'manual_history')",
            (same_day_iso,),
        ).lastrowid

    # Rate 2017 read 5 stars, 2018 read 4 stars, and same-day saved book 1 star inline
    assert client.put(f"/api/reading-history/{read_2017}", json={"rating": 5}).status_code == 200
    assert client.put(f"/api/reading-history/{read_2018}", json={"rating": 4}).status_code == 200
    assert client.put(f"/api/reading-history/{read_sameday}", json={"rating": 1}).status_code == 200

    # Verify frozen base ranker neighbor curve depends solely on reads.read_at (8-year timescale)
    probe_candidates = [
        {
            "id": 999,
            "title": "Probe Neighbor Work",
            "author": "Different Neighbor Author",
            "description": "Solar myth exploration",
            "genres": '["Solar myth"]',
        }
    ]
    reads_after_rating = [
        dict(r)
        for r in rows("SELECT * FROM reads WHERE id=? ORDER BY id", (read_2017,))
    ] + [
        {
            "id": 99999,
            "title": "Recent Orthogonal Anchor",
            "author": "Other Author",
            "rating": 4.0,
            "read_at": today_iso,
        }
    ]
    read_vecs = [[1.0, 0.0], [0.6, 0.8]]
    cand_vecs = [[0.8, 0.6]]
    scored_with_real_dates = rank_candidates(
        reads_after_rating, read_vecs, [dict(c) for c in probe_candidates], cand_vecs
    )[0]["score"]
    scored_if_2017_moved_to_today = rank_candidates(
        [{**reads_after_rating[0], "read_at": today_iso}, reads_after_rating[1]],
        read_vecs,
        [dict(c) for c in probe_candidates],
        cand_vecs,
    )[0]["score"]
    assert scored_with_real_dates < scored_if_2017_moved_to_today

    ev_2017_before = row(
        "SELECT metadata FROM recommendation_events WHERE candidate_id=? AND event_type='read'",
        (cand_2017,),
    )
    meta_2017_before = json.loads(ev_2017_before["metadata"])
    assert "rated_at" in meta_2017_before
    initial_rated_at = meta_2017_before["rated_at"]

    # Editing completion date (read_at) and running batch attribute_read_outcomes preserves rated_at
    date_edit = client.put(
        f"/api/reading-history/{read_2017}",
        json={"read_at": "2017-01-15"},
    )
    assert date_edit.status_code == 200
    attribute_read_outcomes()

    ev_2017_after = row(
        "SELECT occurred_at, metadata FROM recommendation_events WHERE candidate_id=? AND event_type='read'",
        (cand_2017,),
    )
    assert ev_2017_after["occurred_at"] == "2017-01-15"
    assert json.loads(ev_2017_after["metadata"])["rated_at"] == initial_rated_at

    # Live observations retain 2017 (5-star), 2018 (4-star), and same-day 1-star override (label 0.0)
    with transaction() as con:
        loaded_events = load_interaction_events(con)
    obs = _latest_observations(loaded_events, now=datetime.now(UTC))
    obs_by_cid = {int(item["candidate_id"]): item for item in obs}
    assert obs_by_cid[int(cand_2017)]["label"] == pytest.approx(1.0)
    assert obs_by_cid[int(cand_2017)]["weight"] >= 0.05
    assert obs_by_cid[int(cand_2018)]["label"] == pytest.approx(1.0)
    assert obs_by_cid[int(cand_2018)]["weight"] >= 0.80
    assert obs_by_cid[int(cand_sameday)]["label"] == pytest.approx(0.0)


def test_multi_edition_duplicate_and_manual_read_attribution_matrix(database):
    headers = authenticated_headers()
    client = TestClient(app, headers=headers)

    with transaction() as con:
        source_id = con.execute("SELECT id FROM sources LIMIT 1").fetchone()[0]
        con.execute("UPDATE sources SET enabled=1 WHERE id=?", (source_id,))
        con.execute(
            "INSERT INTO recommendation_runs(id, policy, policy_version, candidate_count, metadata, created_at) "
            "VALUES('run-editions', 'champion', 'v1', 10, '{}', '2026-01-01T10:00:00+00:00')"
        )

        rank_counter = 0

        def insert_candidate(
            title: str,
            author: str,
            key: str,
            *,
            isbn13: str | None = None,
            work_id: str | None = None,
            provider: str = "openlibrary",
            exposed: bool = True,
        ) -> int:
            nonlocal rank_counter
            cid = int(
                con.execute(
                    "INSERT INTO candidates(title,author,isbn13,score,status,source_id,normalized_key) "
                    "VALUES(?,?,?,75.0,'recommended',?,?)",
                    (title, author, isbn13 or "", source_id, key),
                ).lastrowid
            )
            con.execute(
                "INSERT OR REPLACE INTO candidate_quality(candidate_id,quality_status,quality_score,work_id,provider) "
                "VALUES(?,'accepted',1.0,?,?)",
                (cid, work_id or "", provider if work_id else ""),
            )
            if exposed:
                rank_counter += 1
                con.execute(
                    "INSERT INTO recommendation_impressions(run_id,candidate_id,rank,score,propensity,presented_at) "
                    "VALUES('run-editions',?,?,75.0,1.0,'2026-01-01T10:00:00+00:00')",
                    (cid, rank_counter),
                )
            return cid

        # 1. Subtitle variant
        c_subtitle = insert_candidate("Project Hail Mary: A Novel", "Andy Weir", "ed-sub")
        r_subtitle = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) "
                "VALUES('Project Hail Mary','Andy Weir',NULL,'2026-02-01','goodreads_csv')"
            ).lastrowid
        )

        # 2. Co-author / additional_authors variant
        c_coauthor = insert_candidate("Good Omens", "Terry Pratchett & Neil Gaiman", "ed-co")
        r_coauthor = int(
            con.execute(
                "INSERT INTO reads(title,author,additional_authors,rating,read_at,source) "
                "VALUES('Good Omens','Terry Pratchett','[\"Neil Gaiman\"]',NULL,'2026-02-02','goodreads_csv')"
            ).lastrowid
        )

        # 3. ISBN-10 / ISBN-13 variant across localized titles
        c_isbn = insert_candidate(
            "Der Wüstenplanet", "Frank Herbert", "ed-isbn", isbn13="9780441172719"
        )
        r_isbn = int(
            con.execute(
                "INSERT INTO reads(title,author,isbn,rating,read_at,source) "
                "VALUES('Dune','Frank Herbert','0441172717',NULL,'2026-02-03','goodreads_csv')"
            ).lastrowid
        )

        # 4. Verified work ID in read_metadata
        c_work = insert_candidate(
            "Translated Butler Edition",
            "Octavia E. Butler",
            "ed-work",
            work_id="/works/OL900900W",
            provider="openlibrary",
        )
        r_work = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) "
                "VALUES('Kindred','Octavia Butler',NULL,'2026-02-04','goodreads_csv')"
            ).lastrowid
        )
        r_work_hash = read_metadata_identity_hash(
            dict(con.execute("SELECT * FROM reads WHERE id=?", (r_work,)).fetchone())
        )
        con.execute(
            "INSERT INTO read_metadata(read_id,verified_work_id,identity_provider,identity_provider_id,identity_hash) "
            "VALUES(?,'/works/OL900900W','openlibrary','/works/OL900900W',?)",
            (r_work, r_work_hash),
        )

        # 5. Exposed subtitle edition vs unexposed exact-identity duplicate
        c_dup_exposed = insert_candidate(
            "Hyperion: A Novel", "Dan Simmons", "ed-dup-exp", exposed=True
        )
        c_dup_unexposed = insert_candidate(
            "Hyperion", "Dan Simmons", "ed-dup-unexp", exposed=False
        )
        r_dup = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) "
                "VALUES('Hyperion','Dan Simmons',NULL,'2026-02-05','goodreads_csv')"
            ).lastrowid
        )

        # 6. Manual-read action clicked on an unexposed duplicate while sibling edition was exposed
        c_manual_exposed = insert_candidate(
            "Children of Time: Deluxe Edition", "Adrian Tchaikovsky", "ed-man-exp", exposed=True
        )
        c_manual_clicked = insert_candidate(
            "Children of Time", "Adrian Tchaikovsky", "ed-man-click", exposed=False
        )

    for read_id, expected_cid in (
        (r_subtitle, c_subtitle),
        (r_coauthor, c_coauthor),
        (r_isbn, c_isbn),
        (r_work, c_work),
        (r_dup, c_dup_exposed),
    ):
        resp = client.put(f"/api/reading-history/{read_id}", json={"rating": 5})
        assert resp.status_code == 200
        outcome = row(
            "SELECT o.*, i.candidate_id, i.run_id "
            "FROM recommendation_outcomes o "
            "JOIN recommendation_impressions i ON i.id = o.impression_id "
            "WHERE o.read_id=?",
            (read_id,),
        )
        assert outcome is not None, f"Missing outcome for read_id={read_id}"
        assert int(outcome["candidate_id"]) == expected_cid
        assert outcome["label_kind"] == "rating_positive"
        assert outcome["run_id"] == "run-editions"

    assert (
        row(
            "SELECT 1 FROM recommendation_outcomes o "
            "JOIN recommendation_impressions i ON i.id = o.impression_id "
            "WHERE i.candidate_id=?",
            (c_dup_unexposed,),
        )
        is None
    )

    # Case 6: Manual read on unexposed duplicate links outcome to exposed sibling while keeping contract metadata
    manual_resp = client.post(f"/api/recommendations/{c_manual_clicked}/read", json={"rating": 5})
    assert manual_resp.status_code == 200
    manual_read = row("SELECT id FROM reads WHERE title='Children of Time'")
    manual_outcome = row(
        "SELECT o.*, i.candidate_id "
        "FROM recommendation_outcomes o "
        "JOIN recommendation_impressions i ON i.id = o.impression_id "
        "WHERE o.read_id=?",
        (manual_read["id"],),
    )
    assert manual_outcome is not None
    assert int(manual_outcome["candidate_id"]) == c_manual_exposed
    assert manual_outcome["label_kind"] == "rating_positive"
    manual_event = row(
        "SELECT metadata FROM recommendation_events WHERE id=?",
        (manual_outcome["event_id"],),
    )
    assert json.loads(manual_event["metadata"]) == {
        "read_source": "manual",
        "time_precision": "timestamp",
    }


def test_inline_rating_edits_survive_unrated_goodreads_rss_and_csv_syncs(
    database, monkeypatch
):
    import afterword_engine.ingestion as ingestion_module
    from afterword_engine.ingestion import import_goodreads_rss

    headers = authenticated_headers()
    recs, _run_id = tracked_recommendations(limit=5)
    assert recs
    exposed = recs[0]
    candidate_id = int(exposed["id"])

    with transaction() as con:
        con.execute(
            "UPDATE recommendation_impressions SET presented_at='2026-01-01T00:00:00+00:00' "
            "WHERE candidate_id=?",
            (candidate_id,),
        )

    client = TestClient(app, headers=headers)
    mark_resp = client.post(f"/api/recommendations/{candidate_id}/read", json={})
    assert mark_resp.status_code == 200
    read_id = int(mark_resp.json()["read_id"])

    rate_resp = client.put(f"/api/reading-history/{read_id}", json={"rating": 4})
    assert rate_resp.status_code == 200

    rss_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>{exposed["title"]}</title>
        <author_name>{exposed["author"]}</author_name>
        <user_rating>0</user_rating>
        <user_read_at>2026/02/01</user_read_at>
      </item>
    </channel></rss>""".encode("utf-8")

    async def fake_fetch_bytes(*_args, **_kwargs):
        return rss_xml, "application/rss+xml"

    monkeypatch.setattr(ingestion_module, "fetch_bytes", fake_fetch_bytes)
    assert (
        asyncio.run(
            import_goodreads_rss(
                "https://www.goodreads.com/review/list_rss/reader?shelf=read"
            )
        )
        == 1
    )

    csv_payload = (
        "Title,Author,My Rating,Date Read,Exclusive Shelf\n"
        f'"{exposed["title"]}","{exposed["author"]}",0,2026/02/01,read\n'
    ).encode("utf-8")
    upload_resp = client.post(
        "/api/import/csv",
        files={"file": ("goodreads_export.csv", csv_payload, "text/csv")},
    )
    assert upload_resp.status_code == 200

    history_resp = client.get("/api/reading-history")
    assert history_resp.status_code == 200
    stored_item = next(item for item in history_resp.json() if item["id"] == read_id)
    assert stored_item["rating"] == 4
    assert row("SELECT rating FROM reads WHERE id=?", (read_id,))["rating"] == pytest.approx(4.0)

    outcome = row("SELECT * FROM recommendation_outcomes WHERE read_id=?", (read_id,))
    assert outcome["label_kind"] == "rating_positive"
    assert outcome["label"] == pytest.approx(1.0)
    assert outcome["confidence"] == pytest.approx(1.0)
    assert row(
        "SELECT value FROM recommendation_events WHERE id=?",
        (outcome["event_id"],),
    )["value"] == pytest.approx(4.0)


def test_migration_34_repairs_stored_zero_ratings_updates_outcomes_preserves_metadata_and_is_idempotent(
    tmp_path: Path, monkeypatch
):
    import hashlib
    import sqlite3
    import zlib
    from afterword_engine.database import MIGRATIONS, _execute_migration_script, connect
    from afterword_engine.decision_evidence import (
        EVIDENCE_SCHEMA_VERSION,
        POLICY,
        POLICY_VERSION,
        archive_recommendation_event,
        archive_recommendation_outcome,
        load_decision_evidence,
    )

    affected_db = tmp_path / "upgrade_v33_zero_ratings.db"
    monkeypatch.setattr(settings, "db", str(affected_db))

    run_id = "run-v33-0001"
    checked_at = "2026-08-01T12:00:00+00:00"

    raw_con = sqlite3.connect(affected_db)
    try:
        raw_con.execute(
            "CREATE TABLE schema_migrations ("
            "version INTEGER PRIMARY KEY, "
            "applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
        )
        for version, script in MIGRATIONS:
            if version >= 34:
                break
            _execute_migration_script(raw_con, script)
            raw_con.execute("INSERT INTO schema_migrations(version) VALUES(?)", (version,))

        raw_con.row_factory = sqlite3.Row
        source_id = raw_con.execute(
            "INSERT INTO sources(name, url, kind, enabled) "
            "VALUES('Feed', 'https://example.com/rss', 'rss', 1) RETURNING id"
        ).fetchone()[0]
        candidate_id = raw_con.execute(
            "INSERT INTO candidates(source_id, title, author, status, score, normalized_key) "
            "VALUES(?, 'Piranesi', 'Susanna Clarke', 'read', 84.0, 'piranesi susanna clarke') "
            "RETURNING id",
            (source_id,),
        ).fetchone()[0]
        raw_con.execute(
            "UPDATE candidate_quality SET quality_status='accepted', metadata_confidence=1.0 "
            "WHERE candidate_id=?",
            (candidate_id,),
        )
        raw_con.execute(
            "INSERT INTO recommendation_runs("
            "id, policy, policy_version, session_id, candidate_count, metadata, created_at"
            ") VALUES(?, ?, ?, '', 1, '{}', '2026-07-01T10:00:00+00:00')",
            (run_id, POLICY, POLICY_VERSION),
        )
        empty_payload = json.dumps(
            {
                "schema_version": EVIDENCE_SCHEMA_VERSION,
                "stage_inputs": {"impression_fatigue": {}, "llm_rerank": {}},
            }
        ).encode("utf-8")
        compressed_payload = zlib.compress(empty_payload)
        raw_con.execute(
            "INSERT INTO recommendation_run_evidence("
            "run_id, schema_version, capture_status, captured_at, payload_encoding, "
            "payload, payload_sha256, payload_bytes, vector_count"
            ") VALUES(?, ?, 'complete', '2026-07-01T10:00:00+00:00', 'zlib-json', ?, ?, ?, 0)",
            (
                run_id,
                EVIDENCE_SCHEMA_VERSION,
                compressed_payload,
                hashlib.sha256(empty_payload).hexdigest(),
                len(empty_payload),
            ),
        )
        impression_id = raw_con.execute(
            "INSERT INTO recommendation_impressions("
            "run_id, candidate_id, rank, score, propensity, presented_at"
            ") VALUES(?, ?, 1, 84.0, 1.0, '2026-07-01T10:00:00+00:00') RETURNING id",
            (run_id, candidate_id),
        ).fetchone()[0]
        impression_row = dict(
            raw_con.execute(
                "SELECT id, run_id, rank, score, propensity, presented_at, visible_at "
                "FROM recommendation_impressions WHERE id=?",
                (impression_id,),
            ).fetchone()
        )

        # Row 1: Exposed read stored with buggy 0.0 rating, negative outcome, and cached metadata
        read_1_id = raw_con.execute(
            "INSERT INTO reads("
            "title, author, rating, read_at, isbn, source, openlibrary_work_id, "
            "openlibrary_lookup_attempted_at"
            ") VALUES('Piranesi', 'Susanna Clarke', 0.0, '2026/07/10', '9781635575637', "
            "'goodreads_rss', '/works/OL20899838W', ?) RETURNING id",
            (checked_at,),
        ).fetchone()[0]
        read_1_pre = dict(raw_con.execute("SELECT * FROM reads WHERE id=?", (read_1_id,)).fetchone())
        expected_identity_hash = read_metadata_identity_hash(read_1_pre)
        raw_con.execute(
            "INSERT INTO read_metadata("
            "read_id, verified_work_id, identity_provider, identity_provider_id, "
            "identity_hash, description, genres, metadata_checked_at"
            ") VALUES(?, '/works/OL20899838W', 'openlibrary', '/works/OL20899838W', ?, "
            "'A house of infinite halls.', '[\"Fantasy\"]', ?)",
            (read_1_id, expected_identity_hash, checked_at),
        )
        raw_con.execute(
            "INSERT INTO metadata_field_provenance("
            "entity_type, entity_id, field, provider, provider_id, confidence, source_payload, verified_at"
            ") VALUES('read', ?, 'description', 'openlibrary', '/works/OL20899838W', 0.95, '{}', ?)",
            (read_1_id, checked_at),
        )

        event_key = f"read:{read_1_id:08d}"
        event_id = raw_con.execute(
            "INSERT INTO recommendation_events("
            "event_key, run_id, candidate_id, event_type, value, source, occurred_at, metadata"
            ") VALUES(?, ?, ?, 'read', 0.0, 'read_import', '2026/07/10', "
            "'{\"read_source\":\"goodreads_rss\",\"time_precision\":\"day\"}') RETURNING id",
            (event_key, run_id, candidate_id),
        ).fetchone()[0]
        raw_con.execute(
            "INSERT INTO recommendation_outcomes("
            "impression_id, event_id, read_id, label, label_kind, confidence, attributed_at"
            ") VALUES(?, ?, ?, 0.0, 'rating_negative', 1.0, '2026-07-10T12:00:00+00:00')",
            (impression_id, event_id, read_1_id),
        )
        rev_1 = archive_recommendation_event(
            raw_con,
            event_key=event_key,
            run_id=run_id,
            candidate_id=candidate_id,
            event_type="read",
            value=0.0,
            source="read_import",
            occurred_at="2026/07/10",
        )
        assert rev_1 == 1
        assert archive_recommendation_outcome(
            raw_con,
            event_key=event_key,
            event_revision=rev_1,
            candidate_id=candidate_id,
            impression=impression_row,
            label=0.0,
            label_kind="rating_negative",
            confidence=1.0,
            attributed_at="2026-07-10T12:00:00+00:00",
        )

        # Row 2: Unexposed read stored with 0.0 rating
        read_2_id = raw_con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source) "
            "VALUES('Unexposed RSS Book', 'Other Author', 0.0, '2026/07/11', 'goodreads_rss') "
            "RETURNING id"
        ).fetchone()[0]

        # Row 3 & Row 4: Quarter-star StoryGraph rating (0.25) and positive rating (4.5) must stay intact
        read_3_id = raw_con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source) "
            "VALUES('Quarter Star StoryGraph', 'SG Author', 0.25, '2026/07/12', 'storygraph_csv') "
            "RETURNING id"
        ).fetchone()[0]
        read_4_id = raw_con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source) "
            "VALUES('Loved StoryGraph', 'SG Author', 4.5, '2026/07/13', 'storygraph_csv') "
            "RETURNING id"
        ).fetchone()[0]
        raw_con.commit()
    finally:
        raw_con.close()

    initialize(seed_demo=False)

    assert row("SELECT COUNT(*) AS count FROM schema_migrations")["count"] == len(MIGRATIONS)
    assert row("SELECT 1 FROM schema_migrations WHERE version=34") is not None

    assert row("SELECT rating FROM reads WHERE id=?", (read_1_id,))["rating"] is None
    assert row("SELECT rating FROM reads WHERE id=?", (read_2_id,))["rating"] is None
    assert row("SELECT rating FROM reads WHERE id=?", (read_3_id,))["rating"] == pytest.approx(0.25)
    assert row("SELECT rating FROM reads WHERE id=?", (read_4_id,))["rating"] == pytest.approx(4.5)

    # Cached read_metadata and provenance survive rating repair untouched
    read_1_post = row("SELECT * FROM reads WHERE id=?", (read_1_id,))
    assert read_1_post["openlibrary_work_id"] == "/works/OL20899838W"
    assert read_metadata_identity_hash(read_1_post) == expected_identity_hash
    assert row("SELECT description FROM read_metadata WHERE read_id=?", (read_1_id,)) == {
        "description": "A house of infinite halls."
    }
    assert (
        row(
            "SELECT COUNT(*) AS count FROM metadata_field_provenance "
            "WHERE entity_type='read' AND entity_id=?",
            (read_1_id,),
        )["count"]
        == 1
    )

    # Telemetry event and mutable outcome are repaired to completed_unrated
    assert row("SELECT value FROM recommendation_events WHERE id=?", (event_id,))["value"] is None
    repaired_outcome = row("SELECT * FROM recommendation_outcomes WHERE read_id=?", (read_1_id,))
    assert repaired_outcome["label_kind"] == "completed_unrated"
    assert repaired_outcome["label"] == pytest.approx(0.75)
    assert repaired_outcome["confidence"] == pytest.approx(0.4)

    # Append-only evidence tables kept rev 1 and appended rev 2
    evidence_events = rows(
        "SELECT revision, value FROM recommendation_evidence_events "
        "WHERE event_key=? ORDER BY revision",
        (event_key,),
    )
    assert evidence_events == [
        {"revision": 1, "value": 0.0},
        {"revision": 2, "value": None},
    ]
    evidence_outcomes = rows(
        "SELECT event_revision, label_kind, label, confidence "
        "FROM recommendation_evidence_outcomes WHERE event_key=? ORDER BY event_revision",
        (event_key,),
    )
    assert evidence_outcomes == [
        {
            "event_revision": 1,
            "label_kind": "rating_negative",
            "label": pytest.approx(0.0),
            "confidence": pytest.approx(1.0),
        },
        {
            "event_revision": 2,
            "label_kind": "completed_unrated",
            "label": pytest.approx(0.75),
            "confidence": pytest.approx(0.4),
        },
    ]
    with connect() as con:
        replayed = load_decision_evidence(con, run_id)["outcomes"]
    assert len(replayed) == 1
    assert replayed[0]["event_revision"] == 2
    assert replayed[0]["label_kind"] == "completed_unrated"
    assert replayed[0]["label"] == pytest.approx(0.75)

    # Score job queued once; repeated initialize() is idempotent
    queued_scores = rows("SELECT id, kind, status FROM jobs WHERE kind='score'")
    assert len(queued_scores) == 1
    assert queued_scores[0]["status"] == "queued"

    with transaction() as con:
        con.execute("DELETE FROM jobs")
    initialize(seed_demo=False)
    assert rows("SELECT id FROM jobs WHERE kind='score'") == []
    assert (
        row(
            "SELECT COUNT(*) AS count FROM recommendation_evidence_outcomes WHERE event_key=?",
            (event_key,),
        )["count"]
        == 2
    )

    # Clean v33 database without stored <= 0 ratings does not queue an unnecessary score job
    clean_db = tmp_path / "upgrade_v33_clean.db"
    monkeypatch.setattr(settings, "db", str(clean_db))
    clean_con = sqlite3.connect(clean_db)
    try:
        clean_con.execute(
            "CREATE TABLE schema_migrations ("
            "version INTEGER PRIMARY KEY, "
            "applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
        )
        for version, script in MIGRATIONS:
            if version >= 34:
                break
            _execute_migration_script(clean_con, script)
            clean_con.execute("INSERT INTO schema_migrations(version) VALUES(?)", (version,))
        clean_con.execute(
            "INSERT INTO reads(title, author, rating, source) "
            "VALUES('Clean Book', 'Clean Author', 5.0, 'goodreads_csv')"
        )
        clean_con.commit()
    finally:
        clean_con.close()

    initialize(seed_demo=False)
    assert rows("SELECT id FROM jobs WHERE kind='score'") == []


def test_rating_edit_later_date_edit_and_cross_edition_undo_preserve_live_and_archived_outcomes(
    database,
):
    import hashlib
    import zlib
    from afterword_engine.database import connect
    from afterword_engine.decision_evidence import (
        EVIDENCE_SCHEMA_VERSION,
        load_decision_evidence,
    )
    from afterword_engine.event_reversals import filter_active_embedding_signal_events
    from afterword_engine.interaction_personalization import _latest_observations
    from afterword_engine.maintenance import prune_stale_and_dismissed_embeddings

    headers = authenticated_headers()
    client = TestClient(app, headers=headers)
    empty_payload = json.dumps(
        {
            "schema_version": EVIDENCE_SCHEMA_VERSION,
            "stage_inputs": {"impression_fatigue": {}, "llm_rerank": {}},
        }
    ).encode("utf-8")
    compressed_payload = zlib.compress(empty_payload)
    payload_sha = hashlib.sha256(empty_payload).hexdigest()

    with transaction() as con:
        source_id = con.execute("SELECT id FROM sources LIMIT 1").fetchone()[0]
        con.execute("UPDATE sources SET enabled=1 WHERE id=?", (source_id,))
        for run_id, ts in (
            ("run-cross-early", "2026-02-10T10:00:00+00:00"),
            ("run-cross-late", "2026-03-10T10:00:00+00:00"),
        ):
            con.execute(
                "INSERT INTO recommendation_runs("
                "id, policy, policy_version, candidate_count, metadata, created_at"
                ") VALUES(?, 'champion', 'v1', 2, '{}', ?)",
                (run_id, ts),
            )
            con.execute(
                "INSERT INTO recommendation_run_evidence("
                "run_id, schema_version, capture_status, captured_at, payload_encoding, "
                "payload, payload_sha256, payload_bytes, vector_count"
                ") VALUES(?, ?, 'complete', ?, 'zlib-json', ?, ?, ?, 0)",
                (
                    run_id,
                    EVIDENCE_SCHEMA_VERSION,
                    ts,
                    compressed_payload,
                    payload_sha,
                    len(empty_payload),
                ),
            )

        # Edition A: unexposed exact-title sibling
        unexposed_cid = int(
            con.execute(
                "INSERT INTO candidates(title,author,score,status,source_id,normalized_key,genres) "
                "VALUES('Station Eleven','Emily St. John Mandel',79.0,'recommended',?,'se-bare','[\"Literary\"]')",
                (source_id,),
            ).lastrowid
        )
        # Edition B: exposed in run-cross-early (2026-02-10)
        early_exposed_cid = int(
            con.execute(
                "INSERT INTO candidates(title,author,score,status,source_id,normalized_key,genres) "
                "VALUES('Station Eleven: A Novel','Emily St. John Mandel',82.0,'recommended',?,'se-sub','[\"Literary\"]')",
                (source_id,),
            ).lastrowid
        )
        # Edition C: exposed in run-cross-late (2026-03-10) with higher score
        late_exposed_cid = int(
            con.execute(
                "INSERT INTO candidates(title,author,score,status,source_id,normalized_key,genres) "
                "VALUES('Station Eleven (Deluxe Edition)','Emily St. John Mandel',86.0,'recommended',?,'se-deluxe','[\"Literary\"]')",
                (source_id,),
            ).lastrowid
        )
        unrated_partial_cid = int(
            con.execute(
                "INSERT INTO candidates(title,author,score,status,source_id,normalized_key,genres) "
                "VALUES('Ancient Partial Read','Chronicle Writer',65.0,'read',?,'ancient-partial','[\"History\"]')",
                (source_id,),
            ).lastrowid
        )
        for cid in (unexposed_cid, early_exposed_cid, late_exposed_cid, unrated_partial_cid):
            con.execute(
                "INSERT OR REPLACE INTO candidate_quality(candidate_id,quality_status,quality_score) "
                "VALUES(?,'accepted',1.0)",
                (cid,),
            )
        con.execute(
            "INSERT INTO recommendation_impressions(run_id,candidate_id,rank,score,propensity,presented_at) "
            "VALUES('run-cross-early',?,1,82.0,1.0,'2026-02-10T10:00:00+00:00')",
            (early_exposed_cid,),
        )
        con.execute(
            "INSERT INTO recommendation_impressions(run_id,candidate_id,rank,score,propensity,presented_at) "
            "VALUES('run-cross-late',?,1,86.0,1.0,'2026-03-10T10:00:00+00:00')",
            (late_exposed_cid,),
        )
        # Initial read imported BEFORE both exposures (2026-01-15)
        read_id = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) "
                "VALUES('Station Eleven','Emily St. John Mandel',NULL,'2026-01-15','goodreads_csv')"
            ).lastrowid
        )
        con.execute(
            "INSERT INTO recommendation_events("
            "event_key,candidate_id,event_type,value,source,occurred_at,metadata"
            ") VALUES('read:ancient-2017',?,'read',5.0,'read_import','2017',"
            "'{\"read_source\":\"goodreads_csv\",\"time_precision\":\"day\"}')",
            (unrated_partial_cid,),
        )

    # 1. Rating edit while read_at (2026-01-15) precedes all exposures:
    # records read:{read_id:08d} on unexposed_cid with rated_at, zero live/archived outcomes.
    rate_resp = client.put(f"/api/reading-history/{read_id}", json={"rating": 5})
    assert rate_resp.status_code == 200
    ev_initial = row(
        "SELECT id,candidate_id,run_id,value,occurred_at,metadata "
        "FROM recommendation_events WHERE event_key=?",
        (f"read:{read_id:08d}",),
    )
    assert int(ev_initial["candidate_id"]) == unexposed_cid
    assert ev_initial["run_id"] is None
    assert ev_initial["value"] == pytest.approx(5.0)
    rated_at_ts = json.loads(ev_initial["metadata"])["rated_at"]
    assert rated_at_ts
    assert row("SELECT 1 FROM recommendation_outcomes WHERE read_id=?", (read_id,)) is None

    # 2. Partial month date edit ('2026/02' -> '2026-02'): conservative period-start (2026-02-01)
    # still precedes 2026-02-10 exposure (#411), keeping outcomes empty while preserving rated_at.
    partial_resp = client.put(
        f"/api/reading-history/{read_id}",
        json={"read_at": "2026/02", "timezone": "UTC"},
    )
    assert partial_resp.status_code == 200
    assert partial_resp.json()["read_at"] == "2026-02"
    assert row("SELECT 1 FROM recommendation_outcomes WHERE read_id=?", (read_id,)) is None

    # 3. Later date edit to 2026-02-20 (after run-cross-early, before run-cross-late):
    # attributes to early_exposed_cid via read:{read_id:08d}:{early_exposed_cid} without UNIQUE collision!
    mid_date_resp = client.put(
        f"/api/reading-history/{read_id}",
        json={"read_at": "2026-02-20", "timezone": "UTC"},
    )
    assert mid_date_resp.status_code == 200
    mid_outcome = row(
        "SELECT o.label_kind,o.label,i.candidate_id,i.run_id "
        "FROM recommendation_outcomes o "
        "JOIN recommendation_impressions i ON i.id=o.impression_id "
        "WHERE o.read_id=?",
        (read_id,),
    )
    assert mid_outcome is not None
    assert int(mid_outcome["candidate_id"]) == early_exposed_cid
    assert mid_outcome["run_id"] == "run-cross-early"
    assert mid_outcome["label_kind"] == "rating_positive"
    with connect() as con:
        assert [
            (o["candidate_id"], o["label_kind"], o["label"])
            for o in load_decision_evidence(con, "run-cross-early")["outcomes"]
        ] == [(early_exposed_cid, "rating_positive", 1.0)]
        assert load_decision_evidence(con, "run-cross-late")["outcomes"] == []

    # 4. Even later date edit to 2026-03-25 (after run-cross-late):
    # shifts attribution from early_exposed_cid to late_exposed_cid and retracts run-cross-early live & archived outcomes!
    late_date_resp = client.put(
        f"/api/reading-history/{read_id}",
        json={"read_at": "2026-03-25", "timezone": "UTC"},
    )
    assert late_date_resp.status_code == 200
    late_outcomes = rows(
        "SELECT o.label_kind,o.label,i.candidate_id,i.run_id "
        "FROM recommendation_outcomes o "
        "JOIN recommendation_impressions i ON i.id=o.impression_id "
        "WHERE o.read_id=?",
        (read_id,),
    )
    assert len(late_outcomes) == 1
    assert int(late_outcomes[0]["candidate_id"]) == late_exposed_cid
    assert late_outcomes[0]["run_id"] == "run-cross-late"
    assert late_outcomes[0]["label_kind"] == "rating_positive"
    with connect() as con:
        assert load_decision_evidence(con, "run-cross-early")["outcomes"] == []
        assert [
            (o["candidate_id"], o["label_kind"], o["label"])
            for o in load_decision_evidence(con, "run-cross-late")["outcomes"]
        ] == [(late_exposed_cid, "rating_positive", 1.0)]

    # Displaced sibling events stay synchronized (run_id=None, occurred_at='2026-03-25', rated_at preserved)
    for key in (f"read:{read_id:08d}", f"read:{read_id:08d}:{early_exposed_cid}"):
        displaced = row(
            "SELECT run_id,value,occurred_at,metadata FROM recommendation_events WHERE event_key=?",
            (key,),
        )
        assert displaced["run_id"] is None
        assert displaced["value"] == pytest.approx(5.0)
        assert displaced["occurred_at"] == "2026-03-25"
        assert json.loads(displaced["metadata"])["rated_at"] == rated_at_ts

    # 5. Subsequent rating edit (1.5 stars) updates live & archived outcomes on late_exposed_cid
    neg_rate_resp = client.put(f"/api/reading-history/{read_id}", json={"rating": 1.5})
    assert neg_rate_resp.status_code == 200
    neg_ev = row(
        "SELECT value,metadata FROM recommendation_events WHERE event_key=?",
        (f"read:{read_id:08d}:{late_exposed_cid}",),
    )
    assert neg_ev["value"] == pytest.approx(1.5)
    updated_rated_at = json.loads(neg_ev["metadata"])["rated_at"]
    assert updated_rated_at

    # 6. Feedback + Undo across sibling editions (unexposed_cid and early_exposed_cid):
    # Undo on unexposed_cid and LIFO save -> reject -> undo -> undo on early_exposed_cid
    # produce exact live & archived reversal semantics without touching run-cross-late's rating_negative outcome!
    fb_unexp = client.post(
        f"/api/recommendations/{unexposed_cid}/feedback",
        json={"action": "save"},
    )
    assert fb_unexp.status_code == 200
    assert (
        client.post(
            f"/api/recommendations/{unexposed_cid}/undo",
            json={"decision_id": int(fb_unexp.json()["decision_id"])},
        ).status_code
        == 200
    )

    fb_early_save = client.post(
        f"/api/recommendations/{early_exposed_cid}/feedback",
        json={"action": "save", "run_id": "run-cross-early"},
    )
    assert fb_early_save.status_code == 200
    save_dec_id = int(fb_early_save.json()["decision_id"])
    fb_early_reject = client.post(
        f"/api/recommendations/{early_exposed_cid}/feedback",
        json={"action": "reject", "run_id": "run-cross-early"},
    )
    assert fb_early_reject.status_code == 200
    reject_dec_id = int(fb_early_reject.json()["decision_id"])

    # Undo reject -> restores displaced save outcome (explicit_feedback=1.0) on run-cross-early
    assert (
        client.post(
            f"/api/recommendations/{early_exposed_cid}/undo",
            json={"decision_id": reject_dec_id},
        ).status_code
        == 200
    )
    with connect() as con:
        assert [
            (o["candidate_id"], o["label_kind"], o["label"])
            for o in load_decision_evidence(con, "run-cross-early")["outcomes"]
        ] == [(early_exposed_cid, "explicit_feedback", 1.0)]

    # Undo save -> retracts explicit_feedback from run-cross-early completely
    assert (
        client.post(
            f"/api/recommendations/{early_exposed_cid}/undo",
            json={"decision_id": save_dec_id},
        ).status_code
        == 200
    )

    final_live_outcomes = rows(
        "SELECT o.label_kind,o.label,i.candidate_id,i.run_id "
        "FROM recommendation_outcomes o "
        "JOIN recommendation_impressions i ON i.id=o.impression_id "
        "WHERE o.read_id=? OR i.run_id IN ('run-cross-early','run-cross-late')",
        (read_id,),
    )
    assert len(final_live_outcomes) == 1
    assert int(final_live_outcomes[0]["candidate_id"]) == late_exposed_cid
    assert final_live_outcomes[0]["run_id"] == "run-cross-late"
    assert final_live_outcomes[0]["label_kind"] == "rating_negative"
    assert final_live_outcomes[0]["label"] == pytest.approx(0.0)

    with connect() as con:
        assert load_decision_evidence(con, "run-cross-early")["outcomes"] == []
        archived_late = load_decision_evidence(con, "run-cross-late")
        loaded_events = load_interaction_events(con)
        all_events = [
            dict(r) for r in con.execute("SELECT * FROM recommendation_events ORDER BY id").fetchall()
        ]
        all_feedback = [
            dict(r) for r in con.execute("SELECT * FROM feedback ORDER BY id").fetchall()
        ]
    assert len(archived_late["outcomes"]) == 1
    assert archived_late["outcomes"][0]["candidate_id"] == late_exposed_cid
    assert archived_late["outcomes"][0]["label_kind"] == "rating_negative"
    assert archived_late["outcomes"][0]["label"] == pytest.approx(0.0)

    obs = _latest_observations(loaded_events, now=datetime(2026, 12, 3, tzinfo=UTC))
    obs_by_ident = {item["identity"]: item for item in obs}
    se_ident = next(k for k in obs_by_ident if "station eleven" in k)
    assert obs_by_ident[se_ident]["label"] == pytest.approx(0.0)
    assert obs_by_ident[se_ident]["weight"] >= 0.70
    assert all(int(item["candidate_id"]) != unrated_partial_cid for item in obs)

    active_signal_events = filter_active_embedding_signal_events(all_events, all_feedback)
    active_signal_keys = {ev["event_key"] for ev in active_signal_events}
    assert f"read:{read_id:08d}:{late_exposed_cid}" in active_signal_keys
    assert "read:ancient-2017" in active_signal_keys
    assert not any(str(k).startswith("feedback:") or str(k).startswith("undo-feedback:") for k in active_signal_keys)

    # Maintenance embedding pruning also honors rated_at + normalized_date_sql without SQL error
    prune_result = prune_stale_and_dismissed_embeddings()
    assert prune_result["removed_dismissed"] >= 0


def test_unrated_csv_and_rss_syncs_preserve_bookward_ratings_while_explicit_ratings_update(
    database, monkeypatch
):
    from afterword_engine import ingestion
    from afterword_engine.ingestion import import_csv, import_goodreads_rss

    headers = authenticated_headers()
    recs, run_id = tracked_recommendations(limit=5)
    assert recs and run_id
    exposed_a = recs[0]
    exposed_b = recs[1]

    with transaction() as con:
        con.execute(
            "UPDATE recommendation_impressions SET presented_at='2026-01-01T00:00:00+00:00'"
        )

    # 1. Import unrated Goodreads CSV row (My Rating = 0) -> stored as NULL, completed_unrated
    initial_csv = (
        "Title,Author,My Rating,Date Read,Exclusive Shelf\n"
        f'"{exposed_a["title"]}","{exposed_a["author"]}",0,2026/02/10,read\n'
    ).encode("utf-8")
    assert import_csv(initial_csv) == {"imported": 1, "source": "goodreads_csv"}
    read_a = row(
        "SELECT * FROM reads WHERE title=? AND author=?",
        (exposed_a["title"], exposed_a["author"]),
    )
    assert read_a["rating"] is None
    read_a_id = int(read_a["id"])

    # 2. Save 5-star rating in Bookward via PUT /api/reading-history/{read_id}
    client = TestClient(app, headers=headers)
    put_resp = client.put(f"/api/reading-history/{read_a_id}", json={"rating": 5})
    assert put_resp.status_code == 200
    assert row("SELECT rating FROM reads WHERE id=?", (read_a_id,))["rating"] == pytest.approx(5.0)
    assert (
        row("SELECT label_kind FROM recommendation_outcomes WHERE read_id=?", (read_a_id,))[
            "label_kind"
        ]
        == "rating_positive"
    )

    # 3. Subsequent unrated Goodreads CSV (0 and blank) preserves the 5-star Bookward rating
    unrated_gr_csv = (
        "Title,Author,My Rating,Date Read,Exclusive Shelf\n"
        f'"{exposed_a["title"]}","{exposed_a["author"]}",0,2026/02/10,read\n'
    ).encode("utf-8")
    assert import_csv(unrated_gr_csv) == {"imported": 1, "source": "goodreads_csv"}
    assert row("SELECT rating FROM reads WHERE id=?", (read_a_id,))["rating"] == pytest.approx(5.0)

    blank_gr_csv = (
        "Title,Author,My Rating,Date Read,Exclusive Shelf\n"
        f'"{exposed_a["title"]}","{exposed_a["author"]}","",2026/02/10,read\n'
    ).encode("utf-8")
    assert import_csv(blank_gr_csv) == {"imported": 1, "source": "goodreads_csv"}
    assert row("SELECT rating FROM reads WHERE id=?", (read_a_id,))["rating"] == pytest.approx(5.0)

    # 4. Subsequent unrated StoryGraph CSV (blank and 0.0) also preserves the 5-star Bookward rating
    unrated_sg_csv = (
        "Title,Authors,Read Status,Star Rating,Last Date Read\n"
        f'"{exposed_a["title"]}","{exposed_a["author"]}",read,,2026/02/10\n'
    ).encode("utf-8")
    assert import_csv(unrated_sg_csv) == {"imported": 1, "source": "storygraph_csv"}
    assert row("SELECT rating FROM reads WHERE id=?", (read_a_id,))["rating"] == pytest.approx(5.0)

    zero_sg_csv = (
        "Title,Authors,Read Status,Star Rating,Last Date Read\n"
        f'"{exposed_a["title"]}","{exposed_a["author"]}",read,0.0,2026/02/10\n'
    ).encode("utf-8")
    assert import_csv(zero_sg_csv) == {"imported": 1, "source": "storygraph_csv"}
    assert row("SELECT rating FROM reads WHERE id=?", (read_a_id,))["rating"] == pytest.approx(5.0)

    # 5. Goodreads RSS sync with 0 and 0.0 user_rating normalizes to None and preserves existing rating
    rss_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>{exposed_a["title"]}</title>
        <author_name>{exposed_a["author"]}</author_name>
        <user_rating>0</user_rating>
        <user_read_at>Wed, 11 Feb 2026 00:00:00 +0000</user_read_at>
      </item>
      <item>
        <title>{exposed_b["title"]}</title>
        <author_name>{exposed_b["author"]}</author_name>
        <user_rating>0.0</user_rating>
        <user_read_at>Thu, 12 Feb 2026 00:00:00 +0000</user_read_at>
      </item>
    </channel></rss>""".encode("utf-8")

    async def fake_fetch_bytes(url: str, **kwargs):
        return rss_xml, "application/rss+xml"

    monkeypatch.setattr(ingestion, "fetch_bytes", fake_fetch_bytes)
    rss_url = "https://www.goodreads.com/review/list_rss/12345?key=secret&shelf=read"
    assert asyncio.run(import_goodreads_rss(rss_url)) == 2

    # Existing Bookward rating stays 5.0 and positive
    assert row("SELECT rating FROM reads WHERE id=?", (read_a_id,))["rating"] == pytest.approx(5.0)
    assert (
        row("SELECT label_kind FROM recommendation_outcomes WHERE read_id=?", (read_a_id,))[
            "label_kind"
        ]
        == "rating_positive"
    )

    # Newly imported 0.0 RSS read is stored as NULL and attributed as completed_unrated (never negative)
    read_b = row(
        "SELECT * FROM reads WHERE title=? AND author=?",
        (exposed_b["title"], exposed_b["author"]),
    )
    assert read_b["rating"] is None
    outcome_b = row("SELECT * FROM recommendation_outcomes WHERE read_id=?", (int(read_b["id"]),))
    assert outcome_b["label_kind"] == "completed_unrated"
    assert outcome_b["label"] == pytest.approx(0.75)
    assert outcome_b["confidence"] == pytest.approx(0.4)
    event_b = row("SELECT value FROM recommendation_events WHERE id=?", (outcome_b["event_id"],))
    assert event_b["value"] is None

    # 6. Explicit non-zero external ratings still update reads.rating
    explicit_csv = (
        "Title,Author,My Rating,Date Read,Exclusive Shelf\n"
        f'"{exposed_a["title"]}","{exposed_a["author"]}",4,2026/02/10,read\n'
    ).encode("utf-8")
    assert import_csv(explicit_csv) == {"imported": 1, "source": "goodreads_csv"}
    assert row("SELECT rating FROM reads WHERE id=?", (read_a_id,))["rating"] == pytest.approx(4.0)

    explicit_rss_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>{exposed_a["title"]}</title>
        <author_name>{exposed_a["author"]}</author_name>
        <user_rating>3</user_rating>
        <user_read_at>Wed, 11 Feb 2026 00:00:00 +0000</user_read_at>
      </item>
    </channel></rss>""".encode("utf-8")

    async def fake_fetch_explicit_bytes(url: str, **kwargs):
        return explicit_rss_xml, "application/rss+xml"

    monkeypatch.setattr(ingestion, "fetch_bytes", fake_fetch_explicit_bytes)
    assert asyncio.run(import_goodreads_rss(rss_url)) == 1
    assert row("SELECT rating FROM reads WHERE id=?", (read_a_id,))["rating"] == pytest.approx(3.0)


def test_zero_star_read_label_and_legacy_zero_rated_rows_attribute_as_completed_unrated(database):
    from afterword_engine.learning import _read_label, attribute_read_outcomes

    for unrated_input in (None, 0, 0.0, "0", "0.0", -1, -0.5, 6, float("nan"), float("inf"), "", True, False):
        assert _read_label({"rating": unrated_input}) == (0.75, "completed_unrated", 0.4)

    assert _read_label({"rating": 0.25}) == (0.0, "rating_negative", 1.0)
    assert _read_label({"rating": 1}) == (0.0, "rating_negative", 1.0)
    assert _read_label({"rating": 1.75}) == (0.0, "rating_negative", 1.0)
    assert _read_label({"rating": 2}) == (0.0, "rating_negative", 1.0)
    assert _read_label({"rating": 2.5}) == (0.25, "rating_negative", 0.625)
    assert _read_label({"rating": 2.75}) == (0.375, "rating_neutral", 0.4375)
    assert _read_label({"rating": 3}) == (0.5, "rating_neutral", 0.25)
    assert _read_label({"rating": 3.25}) == (0.625, "rating_neutral", 0.4375)
    assert _read_label({"rating": 3.5}) == (0.75, "rating_positive", 0.625)
    assert _read_label({"rating": 3.75}) == (0.875, "rating_positive", 0.8125)
    assert _read_label({"rating": 4}) == (1.0, "rating_positive", 1.0)
    assert _read_label({"rating": 4.5}) == (1.0, "rating_positive", 1.0)
    assert _read_label({"rating": 5}) == (1.0, "rating_positive", 1.0)

    recs, run_id = tracked_recommendations(limit=5)
    assert recs and run_id
    exposed = recs[0]
    with transaction() as con:
        con.execute(
            "UPDATE recommendation_impressions SET presented_at='2026-01-01T00:00:00+00:00' "
            "WHERE candidate_id=?",
            (exposed["id"],),
        )
        legacy_read_id = con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source) VALUES(?,?,0.0,'2026-02-01','goodreads_rss')",
            (exposed["title"], exposed["author"]),
        ).lastrowid

    result = attribute_read_outcomes()
    assert result["reads_attributed"] >= 1
    outcome = row("SELECT * FROM recommendation_outcomes WHERE read_id=?", (legacy_read_id,))
    assert outcome["label_kind"] == "completed_unrated"
    assert outcome["label"] == pytest.approx(0.75)
    assert outcome["confidence"] == pytest.approx(0.4)
    ev = row("SELECT value FROM recommendation_events WHERE id=?", (outcome["event_id"],))
    assert ev["value"] is None
    neg_count = row(
        "SELECT COUNT(*) AS count FROM recommendation_outcomes WHERE label_kind='rating_negative'"
    )["count"]
    assert neg_count == 0


def test_unrated_refreshes_preserve_existing_fractional_ratings_metadata_and_outcomes(
    database, monkeypatch
):
    from afterword_engine import ingestion
    from afterword_engine.ingestion import import_csv, import_goodreads_rss

    headers = authenticated_headers()
    recs, run_id = tracked_recommendations(limit=5)
    assert len(recs) >= 3 and run_id
    cand_pos, cand_neu, cand_neg = recs[0], recs[1], recs[2]

    with transaction() as con:
        con.execute(
            "UPDATE recommendation_impressions SET presented_at='2026-01-01T00:00:00+00:00'"
        )

    # Seed fractional ratings via StoryGraph CSV (4.75, 3.5, 0.25, plus intra-CSV reread with blank rating)
    initial_sg_csv = (
        "Title,Authors,Read Status,Star Rating,Last Date Read,ISBN/UID\n"
        f'"{cand_pos["title"]}","{cand_pos["author"]}, Foreword Contributor",read,4.75,2026/02/01,9780446675505\n'
        f'"{cand_neu["title"]}","{cand_neu["author"]}",read,3.5,2026/02/02,\n'
        f'"{cand_neg["title"]}","{cand_neg["author"]}",read,0.25,2026/02/03,\n'
        '"Reread Fractional Work","Fractional Author",read,4.25,2025/05/10,9780140449136\n'
        '"Reread Fractional Work (Unabridged)","Fractional Author",read,,2026/02/04,\n'
    ).encode("utf-8")
    assert import_csv(initial_sg_csv) == {"imported": 4, "source": "storygraph_csv"}

    pos_id = int(
        row(
            "SELECT id FROM reads WHERE title=? AND author=?",
            (cand_pos["title"], cand_pos["author"]),
        )["id"]
    )
    neu_id = int(
        row(
            "SELECT id FROM reads WHERE title=? AND author=?",
            (cand_neu["title"], cand_neu["author"]),
        )["id"]
    )
    neg_id = int(
        row(
            "SELECT id FROM reads WHERE title=? AND author=?",
            (cand_neg["title"], cand_neg["author"]),
        )["id"]
    )
    reread_row = row(
        "SELECT id, rating, read_at, isbn FROM reads WHERE title='Reread Fractional Work'"
    )
    assert reread_row["rating"] == pytest.approx(4.25)
    assert reread_row["read_at"] == "2026/02/04"
    assert reread_row["isbn"] == "9780140449136"

    # Attach verified Open Library metadata to cand_pos to ensure unchanged/missing ISBN refreshes keep it intact
    checked_at = "2026-02-05T10:00:00+00:00"
    with transaction() as con:
        con.execute(
            "UPDATE reads SET openlibrary_work_id='/works/OL59571W', "
            "openlibrary_lookup_attempted_at=? WHERE id=?",
            (checked_at, pos_id),
        )
        pos_record = dict(con.execute("SELECT * FROM reads WHERE id=?", (pos_id,)).fetchone())
        pos_identity_hash = read_metadata_identity_hash(pos_record)
        con.execute(
            "INSERT INTO read_metadata("
            "read_id, verified_work_id, identity_provider, identity_provider_id, "
            "identity_hash, description, genres, metadata_checked_at"
            ") VALUES(?, '/works/OL59571W', 'openlibrary', '/works/OL59571W', ?, "
            "'Verified fractional read synopsis.', '[\"Sci-Fi\"]', ?)",
            (pos_id, pos_identity_hash, checked_at),
        )
        con.execute(
            "INSERT INTO metadata_field_provenance("
            "entity_type, entity_id, field, provider, provider_id, confidence, source_payload, verified_at"
            ") VALUES('read', ?, 'description', 'openlibrary', '/works/OL59571W', 0.95, '{}', ?)",
            (pos_id, checked_at),
        )

    def assert_fractional_state_preserved() -> None:
        pos_read = row("SELECT * FROM reads WHERE id=?", (pos_id,))
        assert pos_read["rating"] == pytest.approx(4.75)
        assert pos_read["additional_authors"] == "Foreword Contributor"
        assert pos_read["isbn"] == "9780446675505"
        assert pos_read["openlibrary_work_id"] == "/works/OL59571W"
        assert row("SELECT description FROM read_metadata WHERE read_id=?", (pos_id,)) == {
            "description": "Verified fractional read synopsis."
        }
        assert row("SELECT rating FROM reads WHERE id=?", (neu_id,))["rating"] == pytest.approx(3.5)
        assert row("SELECT rating FROM reads WHERE id=?", (neg_id,))["rating"] == pytest.approx(0.25)
        assert row(
            "SELECT rating FROM reads WHERE id=?", (int(reread_row["id"]),)
        )["rating"] == pytest.approx(4.25)

        out_pos = row("SELECT * FROM recommendation_outcomes WHERE read_id=?", (pos_id,))
        assert out_pos["label_kind"] == "rating_positive"
        assert out_pos["label"] == pytest.approx(1.0)
        assert out_pos["confidence"] == pytest.approx(1.0)
        assert row(
            "SELECT value FROM recommendation_events WHERE id=?", (out_pos["event_id"],)
        )["value"] == pytest.approx(4.75)

        out_neu = row("SELECT * FROM recommendation_outcomes WHERE read_id=?", (neu_id,))
        assert out_neu["label_kind"] == "rating_positive"
        assert out_neu["label"] == pytest.approx(0.75)
        assert out_neu["confidence"] == pytest.approx(0.625)
        assert row(
            "SELECT value FROM recommendation_events WHERE id=?", (out_neu["event_id"],)
        )["value"] == pytest.approx(3.5)

        out_neg = row("SELECT * FROM recommendation_outcomes WHERE read_id=?", (neg_id,))
        assert out_neg["label_kind"] == "rating_negative"
        assert out_neg["label"] == pytest.approx(0.0)
        assert out_neg["confidence"] == pytest.approx(1.0)
        assert row(
            "SELECT value FROM recommendation_events WHERE id=?", (out_neg["event_id"],)
        )["value"] == pytest.approx(0.25)

    assert_fractional_state_preserved()

    client = TestClient(app, headers=headers)
    token = client.post("/api/settings/api-tokens", json={"name": "fractional-check"}).json()[
        "token"
    ]
    v1_client = TestClient(app, headers={"Authorization": f"Bearer {token}"})

    # 1. Unrated Goodreads CSV refreshes (0 and blank My Rating, unchanged/blank ISBN)
    for gr_rating_cell, gr_isbn_cell in (("0", "9780446675505"), ("", "")):
        gr_refresh = (
            "Title,Author,Additional Authors,My Rating,Date Read,Exclusive Shelf,ISBN13\n"
            f'"{cand_pos["title"]}","{cand_pos["author"]}","",{gr_rating_cell},2026/02/01,read,{gr_isbn_cell}\n'
            f'"{cand_neu["title"]}","{cand_neu["author"]}","",{gr_rating_cell},2026/02/02,read,\n'
            f'"{cand_neg["title"]}","{cand_neg["author"]}","",{gr_rating_cell},2026/02/03,read,\n'
            f'"Reread Fractional Work","Fractional Author","",{gr_rating_cell},2026/02/04,read,\n'
        ).encode("utf-8")
        resp = client.post(
            "/api/import/csv",
            files={"file": ("goodreads_unrated.csv", gr_refresh, "text/csv")},
        )
        assert resp.status_code == 200
        assert_fractional_state_preserved()

    # 2. Unrated StoryGraph CSV refreshes (blank and 0.0 Star Rating, including edition suffix)
    for sg_rating_cell in ("", "0.0"):
        sg_refresh = (
            "Title,Authors,Read Status,Star Rating,Last Date Read,ISBN/UID\n"
            f'"{cand_pos["title"]} (Unabridged)","{cand_pos["author"]}",read,{sg_rating_cell},2026/02/01,\n'
            f'"{cand_neu["title"]}","{cand_neu["author"]}",read,{sg_rating_cell},2026/02/02,\n'
            f'"{cand_neg["title"]}","{cand_neg["author"]}",read,{sg_rating_cell},2026/02/03,\n'
            f'"Reread Fractional Work","Fractional Author",read,{sg_rating_cell},2026/02/04,\n'
        ).encode("utf-8")
        assert import_csv(sg_refresh) == {"imported": 4, "source": "storygraph_csv"}
        assert_fractional_state_preserved()

    # 3. Unrated Goodreads RSS refresh (0, 0.0, blank, and omitted <user_rating>)
    rss_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>{cand_pos["title"]}</title>
        <author_name>{cand_pos["author"]}</author_name>
        <user_rating>0</user_rating>
        <user_read_at>2026/02/01</user_read_at>
        <isbn13>9780446675505</isbn13>
      </item>
      <item>
        <title>{cand_neu["title"]}</title>
        <author_name>{cand_neu["author"]}</author_name>
        <user_rating>0.0</user_rating>
        <user_read_at>2026/02/02</user_read_at>
      </item>
      <item>
        <title>{cand_neg["title"]}</title>
        <author_name>{cand_neg["author"]}</author_name>
        <user_rating></user_rating>
        <user_read_at>2026/02/03</user_read_at>
      </item>
      <item>
        <title>Reread Fractional Work</title>
        <author_name>Fractional Author</author_name>
        <user_read_at>2026/02/04</user_read_at>
      </item>
    </channel></rss>""".encode("utf-8")

    async def fake_rss_fetch(url: str, **kwargs):
        return rss_xml, "application/rss+xml"

    monkeypatch.setattr(ingestion, "fetch_bytes", fake_rss_fetch)
    rss_url = "https://www.goodreads.com/review/list_rss/12345?key=secret&shelf=read"
    assert asyncio.run(import_goodreads_rss(rss_url)) == 4
    assert_fractional_state_preserved()

    # 4. Date-only PUT /api/reading-history/{id} and unrated POST /api/recommendations/{id}/read preserve fractional ratings
    date_edit = client.put(
        f"/api/reading-history/{pos_id}", json={"read_at": "2026-02-10"}
    )
    assert date_edit.status_code == 200
    assert date_edit.json()["rating"] == pytest.approx(4.75)

    mark_unrated = client.post(
        f"/api/recommendations/{int(cand_pos['id'])}/read", json={}
    )
    assert mark_unrated.status_code == 200
    assert_fractional_state_preserved()

    for api_client, path in ((client, "/api/reading-history"), (v1_client, "/api/v1/reading-history")):
        by_id = {item["id"]: item["rating"] for item in api_client.get(path).json()}
        assert by_id[pos_id] == pytest.approx(4.75)
        assert by_id[neu_id] == pytest.approx(3.5)
        assert by_id[neg_id] == pytest.approx(0.25)


def test_unrated_refreshes_preserve_cleared_ratings_and_completed_unrated_outcomes(
    database, monkeypatch
):
    from afterword_engine import ingestion
    from afterword_engine.ingestion import import_csv, import_goodreads_rss

    headers = authenticated_headers()
    recs, run_id = tracked_recommendations(limit=5)
    assert len(recs) >= 3 and run_id
    cand_whole, cand_fractional, cand_mark_clear = recs[0], recs[1], recs[2]

    with transaction() as con:
        con.execute(
            "UPDATE recommendation_impressions SET presented_at='2026-01-01T00:00:00+00:00'"
        )

    client = TestClient(app, headers=headers)
    token = client.post(
        "/api/settings/api-tokens", json={"name": "clear-check", "scope": "read_write"}
    ).json()[
        "token"
    ]
    v1_client = TestClient(app, headers={"Authorization": f"Bearer {token}"})

    # Seed 1: whole-star Bookward rating (5) -> cleared via PUT /api/reading-history/{id} {"rating": None}
    mark_whole = client.post(
        f"/api/recommendations/{int(cand_whole['id'])}/read", json={"rating": 5}
    )
    assert mark_whole.status_code == 200
    whole_read_id = int(mark_whole.json()["read_id"])
    assert (
        client.put(f"/api/reading-history/{whole_read_id}", json={"rating": None}).status_code
        == 200
    )

    # Seed 2: imported StoryGraph fractional rating (4.5) -> cleared via PUT /api/v1/reading-history/{id} {"rating": None}
    seed_sg = (
        "Title,Authors,Read Status,Star Rating,Last Date Read\n"
        f'"{cand_fractional["title"]}","{cand_fractional["author"]}",read,4.5,2026/02/05\n'
    ).encode("utf-8")
    assert import_csv(seed_sg) == {"imported": 1, "source": "storygraph_csv"}
    frac_read_id = int(
        row(
            "SELECT id FROM reads WHERE title=? AND author=?",
            (cand_fractional["title"], cand_fractional["author"]),
        )["id"]
    )
    assert (
        row("SELECT label_kind FROM recommendation_outcomes WHERE read_id=?", (frac_read_id,))[
            "label_kind"
        ]
        == "rating_positive"
    )
    assert (
        v1_client.put(
            f"/api/v1/reading-history/{frac_read_id}", json={"rating": None}
        ).status_code
        == 200
    )

    # Seed 3: negative 2-star read -> cleared via POST /api/recommendations/{id}/read {"rating": None}
    mark_neg = client.post(
        f"/api/recommendations/{int(cand_mark_clear['id'])}/read", json={"rating": 2}
    )
    assert mark_neg.status_code == 200
    mark_clear_read_id = int(mark_neg.json()["read_id"])
    clear_via_mark = client.post(
        f"/api/recommendations/{int(cand_mark_clear['id'])}/read", json={"rating": None}
    )
    assert clear_via_mark.status_code == 200

    cleared_ids = (whole_read_id, frac_read_id, mark_clear_read_id)
    cleared_cids = (
        int(cand_whole["id"]),
        int(cand_fractional["id"]),
        int(cand_mark_clear["id"]),
    )

    def evidence_counts() -> dict[int, int]:
        return {
            cid: row(
                "SELECT COUNT(*) AS count FROM recommendation_evidence_outcomes WHERE candidate_id=?",
                (cid,),
            )["count"]
            for cid in cleared_cids
        }

    def assert_cleared_state_preserved() -> None:
        for rid in cleared_ids:
            assert row("SELECT rating FROM reads WHERE id=?", (rid,))["rating"] is None
            outcome = row("SELECT * FROM recommendation_outcomes WHERE read_id=?", (rid,))
            assert outcome["label_kind"] == "completed_unrated"
            assert outcome["label"] == pytest.approx(0.75)
            assert outcome["confidence"] == pytest.approx(0.4)
            ev = row("SELECT value FROM recommendation_events WHERE id=?", (outcome["event_id"],))
            assert ev["value"] is None
        assert (
            row(
                "SELECT COUNT(*) AS count FROM recommendation_outcomes "
                "WHERE label_kind IN ('rating_positive', 'rating_negative', 'rating_neutral')"
            )["count"]
            == 0
        )
        for cid in cleared_cids:
            latest_ev = row(
                "SELECT event_key, revision, value FROM recommendation_evidence_events "
                "WHERE candidate_id=? ORDER BY revision DESC LIMIT 1",
                (cid,),
            )
            assert latest_ev["value"] is None
            latest_out = row(
                "SELECT label_kind, label, confidence FROM recommendation_evidence_outcomes "
                "WHERE candidate_id=? ORDER BY event_revision DESC LIMIT 1",
                (cid,),
            )
            assert latest_out["label_kind"] == "completed_unrated"
            assert latest_out["label"] == pytest.approx(0.75)
            assert latest_out["confidence"] == pytest.approx(0.4)

    assert_cleared_state_preserved()

    # 1. Unrated Goodreads CSV refreshes (0 and blank) keep cleared ratings NULL and repeat idempotently
    for idx, gr_rating_cell in enumerate(("0", "")):
        gr_csv = (
            "Title,Author,My Rating,Date Read,Exclusive Shelf\n"
            f'"{cand_whole["title"]}","{cand_whole["author"]}",{gr_rating_cell},2026/02/06,read\n'
            f'"{cand_fractional["title"]}","{cand_fractional["author"]}",{gr_rating_cell},2026/02/06,read\n'
            f'"{cand_mark_clear["title"]}","{cand_mark_clear["author"]}",{gr_rating_cell},2026/02/06,read\n'
        ).encode("utf-8")
        before = evidence_counts() if idx > 0 else None
        assert import_csv(gr_csv) == {"imported": 3, "source": "goodreads_csv"}
        assert_cleared_state_preserved()
        if before is not None:
            assert evidence_counts() == before

    # 2. Unrated StoryGraph CSV refreshes (blank and 0.0, including edition suffix) keep cleared ratings NULL
    for idx, sg_rating_cell in enumerate(("", "0.0")):
        sg_csv = (
            "Title,Authors,Read Status,Star Rating,Last Date Read\n"
            f'"{cand_whole["title"]} (Unabridged)","{cand_whole["author"]}",read,{sg_rating_cell},2026/02/06\n'
            f'"{cand_fractional["title"]}","{cand_fractional["author"]}",read,{sg_rating_cell},2026/02/06\n'
            f'"{cand_mark_clear["title"]}","{cand_mark_clear["author"]}",read,{sg_rating_cell},2026/02/06\n'
        ).encode("utf-8")
        before = evidence_counts() if idx > 0 else None
        assert import_csv(sg_csv) == {"imported": 3, "source": "storygraph_csv"}
        assert_cleared_state_preserved()
        if before is not None:
            assert evidence_counts() == before

    # 3. Unrated Goodreads RSS refresh (0, 0.0, blank, omitted) keeps cleared ratings NULL
    rss_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>{cand_whole["title"]}</title>
        <author_name>{cand_whole["author"]}</author_name>
        <user_rating>0</user_rating>
        <user_read_at>2026/02/06</user_read_at>
      </item>
      <item>
        <title>{cand_fractional["title"]}</title>
        <author_name>{cand_fractional["author"]}</author_name>
        <user_rating>0.0</user_rating>
        <user_read_at>2026/02/06</user_read_at>
      </item>
      <item>
        <title>{cand_mark_clear["title"]}</title>
        <author_name>{cand_mark_clear["author"]}</author_name>
        <user_read_at>2026/02/06</user_read_at>
      </item>
    </channel></rss>""".encode("utf-8")

    async def fake_rss_fetch(url: str, **kwargs):
        return rss_xml, "application/rss+xml"

    monkeypatch.setattr(ingestion, "fetch_bytes", fake_rss_fetch)
    rss_url = "https://www.goodreads.com/review/list_rss/12345?key=secret&shelf=read"
    assert asyncio.run(import_goodreads_rss(rss_url)) == 3
    assert_cleared_state_preserved()

    # 4. Unrated POST /api/recommendations/{id}/read ({}) also keeps cleared rating NULL
    re_mark = client.post(
        f"/api/recommendations/{int(cand_whole['id'])}/read", json={}
    )
    assert re_mark.status_code == 200
    assert_cleared_state_preserved()

    history_by_id = {item["id"]: item["rating"] for item in client.get("/api/reading-history").json()}
    for rid in cleared_ids:
        assert history_by_id[rid] is None


def test_inline_rating_and_date_edits_match_verified_work_subtitle_coauthor_isbn_with_bounded_impressions(
    database,
):
    import re
    from afterword_engine.learning import (
        reconcile_read_outcomes_in_connection,
        sync_read_rating_in_connection,
    )

    headers = authenticated_headers()
    client = TestClient(app, headers=headers)

    with transaction() as con:
        con.execute("DELETE FROM reads")
        con.execute("DELETE FROM candidates")
        source_id = con.execute("SELECT id FROM sources WHERE is_default=1 LIMIT 1").fetchone()[0]
        run_id = "run-inline-parity-01"
        con.execute(
            "INSERT INTO recommendation_runs(id,policy,policy_version,candidate_count,created_at) "
            "VALUES(?,'adaptive','v1',30,'2026-08-01T00:00:00+00:00')",
            (run_id,),
        )

        def add_candidate(
            title: str,
            author: str,
            *,
            score: float = 70.0,
            status: str = "recommended",
            isbn13: str = "",
            quality_isbn13: str | None = None,
            isbn_verified: int = 0,
            audit_version: str = "candidate-quality-v5",
            openlibrary_work_id: str = "",
            work_id: str = "",
            provider: str = "",
            provider_id: str = "",
            exposed_at: str | None = None,
            rank: int = 1,
        ) -> int:
            cid = int(
                con.execute(
                    "INSERT INTO candidates(title,author,genres,description,score,status,source_id,isbn13,normalized_key) "
                    "VALUES(?,?,'[\"speculative\"]','Synopsis',?,?,?,?,?)",
                    (
                        title,
                        author,
                        score,
                        status,
                        source_id,
                        isbn13,
                        f"{title.casefold()}::{author.casefold()}::{score}",
                    ),
                ).lastrowid
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.95,"
                "metadata_confidence=1.0,openlibrary_work_id=?,work_id=?,provider=?,provider_id=?,"
                "isbn13=?,isbn_verified=?,audit_version=? "
                "WHERE candidate_id=?",
                (
                    openlibrary_work_id,
                    work_id,
                    provider,
                    provider_id,
                    isbn13 if quality_isbn13 is None else quality_isbn13,
                    isbn_verified,
                    audit_version,
                    cid,
                ),
            )
            if exposed_at is not None:
                con.execute(
                    "INSERT INTO recommendation_impressions("
                    "run_id,candidate_id,rank,score,propensity,presented_at"
                    ") VALUES(?,?,?,?,0.5,?)",
                    (run_id, cid, rank, score, exposed_at),
                )
            return cid

        # Populate 15 unrelated exposed candidates to verify bounded per-candidate impression queries
        for idx in range(15):
            add_candidate(
                f"Unrelated Catalog Book {idx}",
                f"Other Author {idx}",
                exposed_at="2026-08-02T00:00:00+00:00",
                rank=idx + 10,
            )

        sub_unexposed_id = add_candidate(
            "Glass Meridian: A Novel of the Tides",
            "Mira Solis",
            score=95.0,
            exposed_at=None,
        )
        sub_exposed_low_id = add_candidate(
            "Glass Meridian: Collector's Edition",
            "Mira Solis",
            score=62.0,
            exposed_at="2026-08-03T10:00:00+00:00",
            rank=4,
        )
        sub_exposed_best_id = add_candidate(
            "Glass Meridian: A Novel",
            "Mira Solis",
            score=88.0,
            exposed_at="2026-08-04T10:00:00+00:00",
            rank=2,
        )
        coauthor_cid = add_candidate(
            "This Is How You Lose the Time War",
            "Amal El-Mohtar",
            score=84.0,
            exposed_at="2026-08-05T12:00:00+00:00",
            rank=1,
        )
        add_candidate(
            "Unverified Work Bag Decoy",
            "Unrelated Author",
            score=99.0,
            isbn13="",
            quality_isbn13="9781635421699",
            isbn_verified=0,
            audit_version="candidate-quality-v6",
            exposed_at="2026-08-06T13:00:00+00:00",
            rank=1,
        )
        isbn_cid = add_candidate(
            "L'Anomalie",
            "Hervé Le Tellier",
            score=81.0,
            isbn13="",
            quality_isbn13="9781635421699",
            isbn_verified=1,
            audit_version="candidate-quality-v6",
            exposed_at="2026-08-06T12:00:00+00:00",
            rank=3,
        )
        verified_work_cid = add_candidate(
            "Kalpa Imperial: The Greatest Empire That Never Was",
            "Angélica Gorodischer",
            score=90.0,
            openlibrary_work_id="/works/OL4928172W",
            work_id="1500999888",
            provider="apple_books",
            provider_id="1500999888",
            exposed_at="2026-08-07T12:00:00+00:00",
            rank=5,
        )

        sub_read_id = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) "
                "VALUES('Glass Meridian','Mira Solis',NULL,'2026-08-20','goodreads_csv')"
            ).lastrowid
        )
        coauthor_read_id = int(
            con.execute(
                "INSERT INTO reads(title,author,additional_authors,rating,read_at,source) "
                "VALUES('This Is How You Lose the Time War','Max Gladstone','Amal El-Mohtar',NULL,NULL,'goodreads_csv')"
            ).lastrowid
        )
        isbn_read_id = int(
            con.execute(
                "INSERT INTO reads(title,author,isbn,rating,read_at,source) "
                "VALUES('The Anomaly','Herve Le Tellier','9781635421699',4,NULL,'goodreads_csv')"
            ).lastrowid
        )
        verified_read_id = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) "
                "VALUES('Kalpa Imperial','Ursula K. Le Guin',NULL,'2026-08-22','storygraph_csv')"
            ).lastrowid
        )
        verified_read_record = dict(
            con.execute("SELECT * FROM reads WHERE id=?", (verified_read_id,)).fetchone()
        )
        con.execute(
            "INSERT INTO read_metadata("
            "read_id,verified_work_id,identity_provider,identity_provider_id,identity_hash,metadata_checked_at"
            ") VALUES(?,?,?,?,?,?)",
            (
                verified_read_id,
                "/works/OL4928172W",
                "openlibrary",
                "/works/OL4928172W",
                read_metadata_identity_hash(verified_read_record),
                "2026-08-22T00:00:00+00:00",
            ),
        )
        con.execute(
            "INSERT INTO recommendation_events(event_key,run_id,candidate_id,event_type,value,source,occurred_at,metadata) "
            "VALUES(?,NULL,?,'read',NULL,'read_import','2026-08-20','{\"read_source\":\"goodreads_csv\"}')",
            (f"read:{sub_read_id:08d}", sub_unexposed_id),
        )

    impression_queries: list[str] = []
    with transaction() as con:
        con.execute("UPDATE reads SET rating=5 WHERE id=?", (sub_read_id,))
        sub_updated = dict(con.execute("SELECT * FROM reads WHERE id=?", (sub_read_id,)).fetchone())
        con.set_trace_callback(
            lambda sql: impression_queries.append(sql)
            if "recommendation_impressions" in sql
            else None
        )
        try:
            reconcile_read_outcomes_in_connection(
                con,
                sub_updated,
                read_at_updated=False,
                rating_updated=True,
                rated_at="2026-08-21T09:00:00+00:00",
            )
        finally:
            con.set_trace_callback(None)

    queried_sub_cids = {
        int(match)
        for sql in impression_queries
        if "FROM recommendation_impressions" in sql
        for match in re.findall(r"candidate_id=(\d+)", sql)
    }
    assert queried_sub_cids == {
        sub_unexposed_id,
        sub_exposed_low_id,
        sub_exposed_best_id,
    }
    sub_outcome = row("SELECT * FROM recommendation_outcomes WHERE read_id=?", (sub_read_id,))
    assert sub_outcome is not None
    sub_event = row("SELECT * FROM recommendation_events WHERE id=?", (sub_outcome["event_id"],))
    assert int(sub_event["candidate_id"]) == sub_exposed_best_id
    assert sub_event["event_key"] == f"read:{sub_read_id:08d}:{sub_exposed_best_id}"
    assert json.loads(sub_event["metadata"])["rated_at"] == "2026-08-21T09:00:00+00:00"
    assert sub_outcome["label_kind"] == "rating_positive"

    sync_queries: list[str] = []
    with transaction() as con:
        con.execute("UPDATE reads SET rating=5 WHERE id=?", (verified_read_id,))
        verified_updated = dict(
            con.execute("SELECT * FROM reads WHERE id=?", (verified_read_id,)).fetchone()
        )
        con.set_trace_callback(
            lambda sql: sync_queries.append(sql)
            if "recommendation_impressions" in sql
            else None
        )
        try:
            sync_result = sync_read_rating_in_connection(
                con, verified_updated, rated_at="2026-08-23T12:00:00+00:00"
            )
        finally:
            con.set_trace_callback(None)
    assert sync_result["outcomes_created"] == 1
    queried_sync_cids = {
        int(match)
        for sql in sync_queries
        if "FROM recommendation_impressions" in sql
        for match in re.findall(r"candidate_id=(\d+)", sql)
    }
    assert queried_sync_cids == {verified_work_cid}
    verified_outcome = row("SELECT * FROM recommendation_outcomes WHERE read_id=?", (verified_read_id,))
    assert verified_outcome is not None

    coauthor_put = client.put(
        f"/api/reading-history/{coauthor_read_id}",
        json={"read_at": "2026-08-25", "rating": 5},
    )
    assert coauthor_put.status_code == 200
    coauthor_outcome = row(
        "SELECT o.*, e.candidate_id FROM recommendation_outcomes o "
        "JOIN recommendation_events e ON e.id=o.event_id WHERE o.read_id=?",
        (coauthor_read_id,),
    )
    assert coauthor_outcome is not None
    assert int(coauthor_outcome["candidate_id"]) == coauthor_cid

    isbn_put = client.put(
        f"/api/reading-history/{isbn_read_id}",
        json={"read_at": "2026-08-26"},
    )
    assert isbn_put.status_code == 200
    isbn_outcome = row(
        "SELECT o.*, e.candidate_id FROM recommendation_outcomes o "
        "JOIN recommendation_events e ON e.id=o.event_id WHERE o.read_id=?",
        (isbn_read_id,),
    )
    assert isbn_outcome is not None
    assert int(isbn_outcome["candidate_id"]) == isbn_cid


def test_edited_starter_demo_reads_promote_to_manual_history_and_survive_all_demo_purges(
    tmp_path: Path, monkeypatch
):
    from afterword_engine.ingestion import import_goodreads_csv, import_goodreads_rss

    db_path = tmp_path / "starter_promotion.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=True)

    starter_reads = rows("SELECT * FROM reads WHERE source='demo' ORDER BY id")
    assert len(starter_reads) >= 3
    rated_starter = starter_reads[0]
    dated_starter = starter_reads[1]
    untouched_starters = starter_reads[2:]

    with transaction() as con:
        source_id = con.execute("SELECT id FROM sources WHERE is_default=1 LIMIT 1").fetchone()[0]
        rated_cid = int(
            con.execute(
                "INSERT INTO candidates(title,author,genres,description,score,status,source_id,normalized_key) "
                "VALUES(?,?,'[\"speculative\"]','Rated starter candidate',89,'read',?,?)",
                (
                    rated_starter["title"],
                    rated_starter["author"],
                    source_id,
                    f"{rated_starter['title'].casefold()}::{rated_starter['author'].casefold()}::rated-starter",
                ),
            ).lastrowid
        )
        dated_cid = int(
            con.execute(
                "INSERT INTO candidates(title,author,genres,description,score,status,source_id,normalized_key) "
                "VALUES(?,?,'[\"speculative\"]','Dated starter candidate',88,'read',?,?)",
                (
                    dated_starter["title"],
                    dated_starter["author"],
                    source_id,
                    f"{dated_starter['title'].casefold()}::{dated_starter['author'].casefold()}::dated-starter",
                ),
            ).lastrowid
        )
        for cid in (rated_cid, dated_cid):
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',metadata_confidence=1.0 WHERE candidate_id=?",
                (cid,),
            )
        run_id = "run-starter-demo-01"
        con.execute(
            "INSERT INTO recommendation_runs(id,policy,policy_version,candidate_count,created_at) "
            "VALUES(?,'adaptive','v1',5,'2026-07-01T00:00:00+00:00')",
            (run_id,),
        )
        rated_imp_id = int(
            con.execute(
                "INSERT INTO recommendation_impressions("
                "run_id,candidate_id,rank,score,propensity,presented_at"
                ") VALUES(?,?,1,89.0,0.6,'2026-07-01T00:00:00+00:00')",
                (run_id, rated_cid),
            ).lastrowid
        )
        dated_imp_id = int(
            con.execute(
                "INSERT INTO recommendation_impressions("
                "run_id,candidate_id,rank,score,propensity,presented_at"
                ") VALUES(?,?,2,88.0,0.6,'2026-07-01T00:00:00+00:00')",
                (run_id, dated_cid),
            ).lastrowid
        )
        # Seed pre-existing demo events on BOTH rated_starter and dated_starter to verify $.read_source rewrite
        rated_ev_id = int(
            con.execute(
                "INSERT INTO recommendation_events(event_key,run_id,candidate_id,event_type,value,source,occurred_at,metadata) "
                "VALUES(?,?,?,'read',?,'read_import','2026-07-02T00:00:00+00:00','{\"read_source\":\"demo\",\"time_precision\":\"timestamp\"}')",
                (
                    f"read:{int(rated_starter['id']):08d}",
                    run_id,
                    rated_cid,
                    float(rated_starter["rating"]),
                ),
            ).lastrowid
        )
        con.execute(
            "INSERT INTO recommendation_outcomes(impression_id,event_id,read_id,label,label_kind,confidence,attributed_at) "
            "VALUES(?,?,?,1.0,'rating_positive',1.0,'2026-07-02T00:00:00+00:00')",
            (rated_imp_id, rated_ev_id, int(rated_starter["id"])),
        )
        dated_ev_id = int(
            con.execute(
                "INSERT INTO recommendation_events(event_key,run_id,candidate_id,event_type,value,source,occurred_at,metadata) "
                "VALUES(?,?,?,'read',?,'read_import','2026-07-02T00:00:00+00:00','{\"read_source\":\"demo\",\"time_precision\":\"timestamp\"}')",
                (
                    f"read:{int(dated_starter['id']):08d}",
                    run_id,
                    dated_cid,
                    float(dated_starter["rating"]),
                ),
            ).lastrowid
        )
        con.execute(
            "INSERT INTO recommendation_outcomes(impression_id,event_id,read_id,label,label_kind,confidence,attributed_at) "
            "VALUES(?,?,?,1.0,'rating_positive',1.0,'2026-07-02T00:00:00+00:00')",
            (dated_imp_id, dated_ev_id, int(dated_starter["id"])),
        )
        mark_read_cid = int(
            con.execute(
                "INSERT INTO candidates(title,author,genres,description,score,status,source_id,normalized_key) "
                "VALUES('Fresh Discovery Book','Elena Rostova','[\"fiction\"]','New pick',82,'recommended',?,'fresh::rostova')",
                (source_id,),
            ).lastrowid
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',metadata_confidence=1.0 WHERE candidate_id=?",
            (mark_read_cid,),
        )

    client = TestClient(app, headers=authenticated_headers())

    # 1. Customize first starter read via rating-only edit -> rewrites $.read_source and records $.rated_at
    r_resp = client.put(f"/api/reading-history/{rated_starter['id']}", json={"rating": 4.5})
    assert r_resp.status_code == 200
    assert r_resp.json()["id"] == int(rated_starter["id"])
    assert r_resp.json()["source"] == "manual_history"
    assert r_resp.json()["rating"] == 4.5

    # 2. Customize second starter read via completion-date edit -> rewrites $.read_source
    d_resp = client.put(
        f"/api/reading-history/{dated_starter['id']}",
        json={"read_at": "2026-07-15"},
    )
    assert d_resp.status_code == 200
    assert d_resp.json()["id"] == int(dated_starter["id"])
    assert d_resp.json()["source"] == "manual_history"
    assert d_resp.json()["read_at"] == "2026-07-15"

    rated_ev_meta = json.loads(
        row("SELECT metadata FROM recommendation_events WHERE id=?", (rated_ev_id,))["metadata"]
    )
    assert rated_ev_meta["read_source"] == "manual_history"
    assert isinstance(rated_ev_meta.get("rated_at"), str) and rated_ev_meta["rated_at"]
    dated_ev_meta = json.loads(
        row("SELECT metadata FROM recommendation_events WHERE id=?", (dated_ev_id,))["metadata"]
    )
    assert dated_ev_meta["read_source"] == "manual_history"

    # Trigger purge #1: Mark Read on another candidate
    mark_resp = client.post(f"/api/recommendations/{mark_read_cid}/read", json={"rating": 4})
    assert mark_resp.status_code == 200
    assert row("SELECT COUNT(*) count FROM reads WHERE source='demo'")["count"] == 0
    for untouched in untouched_starters:
        assert (
            row(
                "SELECT id FROM reads WHERE title=? AND author=?",
                (untouched["title"], untouched["author"]),
            )
            is None
        )

    def assert_promoted_intact():
        r1 = row("SELECT * FROM reads WHERE id=?", (rated_starter["id"],))
        r2 = row("SELECT * FROM reads WHERE id=?", (dated_starter["id"],))
        assert r1 is not None and int(r1["id"]) == int(rated_starter["id"])
        assert r1["source"] == "manual_history"
        assert float(r1["rating"]) == 4.5
        assert r2 is not None and int(r2["id"]) == int(dated_starter["id"])
        assert r2["source"] == "manual_history"
        assert r2["read_at"] == "2026-07-15"
        assert row("SELECT status FROM candidates WHERE id=?", (rated_cid,))["status"] == "read"
        assert row("SELECT status FROM candidates WHERE id=?", (dated_cid,))["status"] == "read"
        r1_outcome = row("SELECT * FROM recommendation_outcomes WHERE read_id=?", (rated_starter["id"],))
        r2_outcome = row("SELECT * FROM recommendation_outcomes WHERE read_id=?", (dated_starter["id"],))
        assert r1_outcome is not None and r1_outcome["label_kind"] == "rating_positive"
        assert r2_outcome is not None and r2_outcome["label_kind"] == "rating_positive"

    assert_promoted_intact()

    # Trigger purge #2: Goodreads CSV import
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,rating,source) VALUES('Transient Demo 1','Demo Author',4,'demo')"
        )
    csv_bytes = (
        b"Title,Author,My Rating,Date Read,Exclusive Shelf\n"
        b"Imported Shelf Book,Ada Lovelace,5,2026/08/01,read\n"
    )
    assert import_goodreads_csv(csv_bytes) == 1
    assert row("SELECT COUNT(*) count FROM reads WHERE source='demo'")["count"] == 0
    assert_promoted_intact()

    # Trigger purge #3: Goodreads RSS import
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,rating,source) VALUES('Transient Demo 2','Demo Author',4,'demo')"
        )
    rss_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel><title>Read</title>
      <item>
        <title>RSS Imported Book</title>
        <author_name>Grace Hopper</author_name>
        <user_rating>4</user_rating>
        <user_read_at>Wed, 12 Aug 2026 00:00:00 +0000</user_read_at>
        <user_shelves>read</user_shelves>
      </item>
    </channel></rss>"""

    async def fake_fetch_bytes(*_args, **_kwargs):
        return rss_xml.encode("utf-8"), "application/rss+xml"

    monkeypatch.setattr("afterword_engine.ingestion.fetch_bytes", fake_fetch_bytes)
    assert (
        asyncio.run(
            import_goodreads_rss("https://www.goodreads.com/review/list_rss/12345?shelf=read")
        )
        == 1
    )
    assert row("SELECT COUNT(*) count FROM reads WHERE source='demo'")["count"] == 0
    assert_promoted_intact()

    # Trigger purge #4: Disabling built-in default sample source
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,rating,source) VALUES('Transient Demo 3','Demo Author',4,'demo')"
        )
    toggle_resp = client.put("/api/sources/default/toggle")
    assert toggle_resp.status_code == 200
    assert row("SELECT COUNT(*) count FROM reads WHERE source='demo'")["count"] == 0
    assert_promoted_intact()


def test_load_read_events_uses_index_seeks_and_preserves_manual_and_outcome_branches(
    database,
):
    from afterword_engine.database import MIGRATIONS
    from afterword_engine.learning import load_read_events_for_read_in_connection

    assert MIGRATIONS[-1][0] >= 42
    headers = authenticated_headers()
    client = TestClient(app, headers=headers)

    with transaction() as con:
        con.execute("DELETE FROM reads")
        con.execute("DELETE FROM candidates")
        source_id = con.execute("SELECT id FROM sources WHERE is_default=1 LIMIT 1").fetchone()[0]
        run_id = "run-event-plan-0001"
        con.execute(
            "INSERT INTO recommendation_runs(id,policy,policy_version,candidate_count,created_at) "
            "VALUES(?,'adaptive','v1',10,'2026-08-01T00:00:00+00:00')",
            (run_id,),
        )

        cids: list[int] = []
        for idx in range(5):
            cid = int(
                con.execute(
                    "INSERT INTO candidates(title,author,genres,description,score,status,source_id,normalized_key) "
                    "VALUES(?,?,'[\"speculative\"]','Synopsis',80.0,'recommended',?,?)",
                    (
                        f"Plan Target Book {idx}",
                        f"Plan Author {idx}",
                        source_id,
                        f"plan-book-{idx}",
                    ),
                ).lastrowid
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',metadata_confidence=1.0 "
                "WHERE candidate_id=?",
                (cid,),
            )
            cids.append(cid)

        imp_id = int(
            con.execute(
                "INSERT INTO recommendation_impressions("
                "run_id,candidate_id,rank,score,propensity,presented_at"
                ") VALUES(?,?,1,80.0,0.5,'2026-08-01T01:00:00+00:00')",
                (run_id, cids[3]),
            ).lastrowid
        )
        target_read_id = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) "
                "VALUES('Plan Target Book 0','Plan Author 0',4,'2026-08-10','goodreads_csv')"
            ).lastrowid
        )
        other_read_id = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) "
                "VALUES('Other Read','Other Author',3,'2026-08-10','goodreads_csv')"
            ).lastrowid
        )

        # Populate unrelated retained read and non-read events to ensure no type-index scan
        con.executemany(
            "INSERT INTO recommendation_events(event_key,candidate_id,event_type,value,source,metadata) "
            "VALUES(?,?,'read',4.0,'read_import','{\"read_source\":\"goodreads_csv\"}')",
            [
                (
                    f"manual-read:{cids[0]}:{9000 + i:08d}"
                    if i < 40
                    else f"read:{9000 + i:08d}",
                    cids[i % len(cids)],
                )
                for i in range(300)
            ],
        )

        ev_exact = int(
            con.execute(
                "INSERT INTO recommendation_events(event_key,candidate_id,event_type,value,source,metadata) "
                "VALUES(?,?,'read',4.0,'read_import','{\"read_source\":\"goodreads_csv\"}')",
                (f"read:{target_read_id:08d}", cids[0]),
            ).lastrowid
        )
        ev_suffixed = int(
            con.execute(
                "INSERT INTO recommendation_events(event_key,candidate_id,event_type,value,source,metadata) "
                "VALUES(?,?,'read',4.0,'read_import','{\"read_source\":\"goodreads_csv\"}')",
                (f"read:{target_read_id:08d}:{cids[1]}", cids[1]),
            ).lastrowid
        )
        ev_manual_digits = int(
            con.execute(
                "INSERT INTO recommendation_events(event_key,candidate_id,event_type,value,source,metadata) "
                "VALUES(?,?,'read',4.0,'manual_read','{\"read_source\":\"manual_history\",\"historical\":true}')",
                (f"manual-read:{cids[2]}:{target_read_id:08d}", cids[2]),
            ).lastrowid
        )
        ev_manual_legacy = int(
            con.execute(
                "INSERT INTO recommendation_events(event_key,candidate_id,event_type,value,source,metadata) "
                "VALUES(?,?,'read',4.0,'manual_read','{\"read_source\":\"manual_history\"}')",
                (f"manual-read:legacy:{target_read_id:08d}", cids[1]),
            ).lastrowid
        )
        ev_outcome_linked = int(
            con.execute(
                "INSERT INTO recommendation_events(event_key,run_id,candidate_id,event_type,value,source,metadata) "
                "VALUES('custom-linked-read-event',?,?,'read',4.0,'read_import','{\"read_source\":\"goodreads_csv\"}')",
                (run_id, cids[3]),
            ).lastrowid
        )
        con.execute(
            "INSERT INTO recommendation_outcomes(impression_id,event_id,read_id,label,label_kind,confidence) "
            "VALUES(?,?,?,1.0,'rating_positive',1.0)",
            (imp_id, ev_outcome_linked, target_read_id),
        )
        # Boundary & non-read decoys that must NOT be returned
        save_ev = int(
            con.execute(
                "INSERT INTO recommendation_events(event_key,run_id,candidate_id,event_type,source) "
                "VALUES('decoy-save-linked',?,?,'save','feedback')",
                (run_id, cids[4]),
            ).lastrowid
        )
        imp_decoy = int(
            con.execute(
                "INSERT INTO recommendation_impressions(run_id,candidate_id,rank,score,propensity,presented_at) "
                "VALUES(?,?,2,79.0,0.5,'2026-08-01T01:00:00+00:00')",
                (run_id, cids[4]),
            ).lastrowid
        )
        con.execute(
            "INSERT INTO recommendation_outcomes(impression_id,event_id,read_id,label,label_kind,confidence) "
            "VALUES(?,?,?,1.0,'saved',0.6)",
            (imp_decoy, save_ev, target_read_id),
        )
        con.execute(
            "INSERT INTO recommendation_events(event_key,candidate_id,event_type,value,source) "
            "VALUES(?,?,'read',4.0,'read_import')",
            (f"read:{target_read_id:08d};decoy", cids[4]),
        )
        con.execute(
            "INSERT INTO recommendation_events(event_key,candidate_id,event_type,value,source) "
            "VALUES(?,?,'read',4.0,'manual_read')",
            (f"manual-read:{cids[2]}:{other_read_id:08d}", cids[2]),
        )

        captured_sql: list[str] = []
        con.set_trace_callback(captured_sql.append)
        try:
            all_matched = load_read_events_for_read_in_connection(con, target_read_id)
            digits_matched = load_read_events_for_read_in_connection(
                con,
                target_read_id,
                manual_read_glob=f"manual-read:[0-9]*:{target_read_id:08d}",
            )
        finally:
            con.set_trace_callback(None)

        assert [int(item["id"]) for item in all_matched] == [
            ev_exact,
            ev_suffixed,
            ev_manual_digits,
            ev_manual_legacy,
            ev_outcome_linked,
        ]
        assert [int(item["id"]) for item in digits_matched] == [
            ev_exact,
            ev_suffixed,
            ev_manual_digits,
            ev_outcome_linked,
        ]

        event_select_sql = next(
            stmt for stmt in captured_sql if "FROM recommendation_events" in stmt
        )
        plan_lines = [
            " ".join(str(col) for col in item)
            for item in con.execute(f"EXPLAIN QUERY PLAN {event_select_sql}").fetchall()
        ]
        assert not any("SCAN" in line for line in plan_lines), plan_lines
        assert not any(
            "idx_recommendation_events_type_time" in line for line in plan_lines
        ), plan_lines
        assert any(
            "sqlite_autoindex_recommendation_events_1" in line for line in plan_lines
        ), plan_lines
        assert any(
            "idx_recommendation_outcomes_read" in line for line in plan_lines
        ), plan_lines
        assert any(
            "SEARCH recommendation_events USING INTEGER PRIMARY KEY" in line
            for line in plan_lines
        ), plan_lines

        # Set up historical triage preservation check on _mark_candidate_read_in_connection
        triage_cid = int(
            con.execute(
                "INSERT INTO candidates(title,author,genres,description,score,status,source_id,normalized_key) "
                "VALUES('Triaged Classic','Elena Vance','[\"fiction\"]','Synopsis',85.0,'recommended',?,'triaged::vance')",
                (source_id,),
            ).lastrowid
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',metadata_confidence=1.0 "
            "WHERE candidate_id=?",
            (triage_cid,),
        )
        con.execute(
            "INSERT INTO recommendation_impressions(run_id,candidate_id,rank,score,propensity,presented_at) "
            "VALUES(?,?,3,85.0,0.5,'2026-08-01T02:00:00+00:00')",
            (run_id, triage_cid),
        )

    first_triage = client.post(
        f"/api/recommendations/{triage_cid}/read",
        json={"historical": True},
    )
    assert first_triage.status_code == 200
    triaged_read = row("SELECT * FROM reads WHERE title='Triaged Classic'")
    assert triaged_read is not None
    assert triaged_read["read_at"] is None
    assert (
        row(
            "SELECT * FROM recommendation_outcomes WHERE read_id=?",
            (int(triaged_read["id"]),),
        )
        is None
    )

    # Re-marking without historical=True preserves historical triage (no false attribution)
    second_mark = client.post(
        f"/api/recommendations/{triage_cid}/read",
        json={"rating": 5},
    )
    assert second_mark.status_code == 200
    triaged_after = row("SELECT * FROM reads WHERE id=?", (int(triaged_read["id"]),))
    assert triaged_after["read_at"] is None
    assert float(triaged_after["rating"]) == 5.0
    assert (
        row(
            "SELECT * FROM recommendation_outcomes WHERE read_id=?",
            (int(triaged_read["id"]),),
        )
        is None
    )


def test_candidate_identity_cache_parity_fallbacks_uncommitted_edits_and_lru_bounds(
    tmp_path: Path, monkeypatch
):
    from afterword_engine import learning as learning_mod
    from afterword_engine.learning import select_best_candidate_for_read_in_connection

    db_path = tmp_path / "cache_parity.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)
    headers = authenticated_headers()
    client = TestClient(app, headers=headers)

    with transaction() as con:
        source_id = con.execute("SELECT id FROM sources LIMIT 1").fetchone()[0]
        run_id = "run-cache-parity-01"
        con.execute(
            "INSERT INTO recommendation_runs(id,policy,policy_version,candidate_count,created_at) "
            "VALUES(?,'adaptive','v1',25,'2026-08-01T00:00:00+00:00')",
            (run_id,),
        )

        def insert_candidate(
            title: str,
            author: str,
            *,
            score: float = 75.0,
            status: str = "recommended",
            isbn13: str = "",
            work_id: str = "",
            provider: str = "",
            quality_status: str = "accepted",
            exposed_at: str | None = None,
            rank: int = 1,
        ) -> int:
            cid = int(
                con.execute(
                    "INSERT INTO candidates(title,author,genres,description,score,status,source_id,isbn13,normalized_key) "
                    "VALUES(?,?,'[\"fiction\"]','Synopsis',?,?,?,?,?)",
                    (
                        title,
                        author,
                        score,
                        status,
                        source_id,
                        isbn13,
                        f"{title.casefold()}::{author.casefold()}::{score}::{isbn13}",
                    ),
                ).lastrowid
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status=?,metadata_confidence=1.0,"
                "work_id=?,provider=?,isbn13=?,isbn_verified=?,audit_version='candidate-quality-v6' "
                "WHERE candidate_id=?",
                (
                    quality_status,
                    work_id,
                    provider,
                    isbn13,
                    1 if isbn13 else 0,
                    cid,
                ),
            )
            if exposed_at is not None:
                con.execute(
                    "INSERT INTO recommendation_impressions("
                    "run_id,candidate_id,rank,score,propensity,presented_at"
                    ") VALUES(?,?,?,?,0.5,?)",
                    (run_id, cid, rank, score, exposed_at),
                )
            return cid

        for idx in range(20):
            insert_candidate(
                f"Background Catalog Title {idx}",
                f"Background Writer {idx}",
                exposed_at="2026-08-02T00:00:00+00:00",
                rank=idx + 10,
            )

        # 1. _NON_AUTHOR_KEYS book_identity fallback ("Anonymous", "Various Authors")
        anon_cid = insert_candidate(
            "Sir Gawain and the Green Knight",
            "Anonymous",
            score=83.0,
            exposed_at="2026-08-03T12:00:00+00:00",
            rank=1,
        )
        insert_candidate(
            "The Cloud of Unknowing",
            "Anonymous",
            score=91.0,
            exposed_at="2026-08-03T13:00:00+00:00",
            rank=2,
        )
        various_exposed_cid = insert_candidate(
            "Arabic Star Tales",
            "Various Authors",
            score=86.0,
            exposed_at="2026-08-04T12:00:00+00:00",
            rank=3,
        )
        various_clicked_cid = insert_candidate(
            "Arabic Star Tales (Unabridged)",
            "Various Authors",
            score=79.0,
            status="saved",
            exposed_at=None,
        )

        # 2. Cross-edition extra_match_rows link via shared ISBN when existing read lacks ISBN
        edition_exposed_cid = insert_candidate(
            "Solaris",
            "Stanislaw Lem",
            score=89.0,
            isbn13="9780156027601",
            exposed_at="2026-08-05T09:00:00+00:00",
            rank=4,
        )
        edition_clicked_cid = insert_candidate(
            "Solaris: Definitive Edition",
            "Stanisław Lem & Bill Johnston",
            score=77.0,
            status="saved",
            isbn13="9780156027601",
            exposed_at=None,
        )
        con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source) "
            "VALUES('Solaris: Definitive Edition','Stanisław Lem & Bill Johnston',NULL,'2026-08-12T10:00:00+00:00','manual')"
        )

        # 3. Two candidates for score/status live-column refresh check without cache rebuild
        twin_low_cid = insert_candidate(
            "The Left Hand of Darkness",
            "Ursula K. Le Guin",
            score=72.0,
            status="recommended",
            exposed_at="2026-08-06T10:00:00+00:00",
            rank=5,
        )
        twin_high_cid = insert_candidate(
            "The Left Hand of Darkness: 50th Anniversary Edition",
            "Ursula K. Le Guin",
            score=88.0,
            status="recommended",
            exposed_at="2026-08-06T10:00:00+00:00",
            rank=6,
        )

        anon_read_id = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) "
                "VALUES('Sir Gawain and the Green Knight','Anonymous',NULL,'2026-08-15','goodreads_csv')"
            ).lastrowid
        )
        twin_read_id = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) "
                "VALUES('The Left Hand of Darkness: A Novel','Ursula K. Le Guin',5,'2026-08-16','goodreads_csv')"
            ).lastrowid
        )

    # _NON_AUTHOR_KEYS inline PUT attributes to matching "Anonymous" work without matching unrelated "Anonymous" books
    anon_put = client.put(f"/api/reading-history/{anon_read_id}", json={"rating": 5})
    assert anon_put.status_code == 200
    anon_outcome = row(
        "SELECT o.*, e.candidate_id FROM recommendation_outcomes o "
        "JOIN recommendation_events e ON e.id=o.event_id WHERE o.read_id=?",
        (anon_read_id,),
    )
    assert anon_outcome is not None
    assert int(anon_outcome["candidate_id"]) == anon_cid

    # Cross-edition Mark Read links unexposed clicked edition to exposed sibling edition via extra_match_rows
    mark_edition = client.post(
        f"/api/recommendations/{edition_clicked_cid}/read",
        json={"rating": 4},
    )
    assert mark_edition.status_code == 200
    edition_read = row("SELECT * FROM reads WHERE title='Solaris: Definitive Edition'")
    edition_outcome = row(
        "SELECT o.*, e.candidate_id FROM recommendation_outcomes o "
        "JOIN recommendation_events e ON e.id=o.event_id WHERE o.read_id=?",
        (int(edition_read["id"]),),
    )
    assert edition_outcome is not None
    assert int(edition_outcome["candidate_id"]) == edition_exposed_cid

    # _NON_AUTHOR_KEYS extra_match_rows fallback on Mark Read ("Various Authors")
    mark_various = client.post(
        f"/api/recommendations/{various_clicked_cid}/read",
        json={"rating": 5},
    )
    assert mark_various.status_code == 200
    various_read = row("SELECT * FROM reads WHERE author='Various Authors'")
    various_outcome = row(
        "SELECT o.*, e.candidate_id FROM recommendation_outcomes o "
        "JOIN recommendation_events e ON e.id=o.event_id WHERE o.read_id=?",
        (int(various_read["id"]),),
    )
    assert various_outcome is not None
    assert int(various_outcome["candidate_id"]) == various_exposed_cid

    # Warm cache hit avoids reparsing catalog candidates while still reading live score/status via WHERE c.id IN (...)
    real_parse_keys = learning_mod.book_row_exact_and_prefix_match_keys
    parse_calls: list[object] = []

    def counting_parse_keys(item):
        parse_calls.append(item)
        return real_parse_keys(item)

    monkeypatch.setattr(
        learning_mod, "book_row_exact_and_prefix_match_keys", counting_parse_keys
    )

    read_dt = datetime(2026, 8, 16, tzinfo=UTC)
    with transaction() as con:
        twin_read = dict(con.execute("SELECT * FROM reads WHERE id=?", (twin_read_id,)).fetchone())
        parse_calls.clear()
        best_before, imp_before = select_best_candidate_for_read_in_connection(
            con, twin_read, read_time=read_dt, day_precision=True
        )
        assert best_before is not None and imp_before is not None
        assert int(best_before["id"]) == twin_high_cid
        # Warm cache: only enriched_read was parsed (1 call, 0 catalog candidate reparses)
        assert len(parse_calls) == 1

        # Mutate live score & status without changing identity columns -> still a cache hit, but new winner!
        con.execute(
            "UPDATE candidates SET status='rejected', score=40.0 WHERE id=?",
            (twin_high_cid,),
        )
        con.execute("UPDATE candidates SET score=96.0 WHERE id=?", (twin_low_cid,))
        parse_calls.clear()
        candidate_sql: list[str] = []
        con.set_trace_callback(
            lambda sql: candidate_sql.append(sql)
            if "FROM candidates c" in sql and "c.score" in sql
            else None
        )
        try:
            best_after, imp_after = select_best_candidate_for_read_in_connection(
                con, twin_read, read_time=read_dt, day_precision=True
            )
        finally:
            con.set_trace_callback(None)
        assert len(parse_calls) == 1
        assert best_after is not None and imp_after is not None
        assert int(best_after["id"]) == twin_low_cid
        assert float(best_after["score"]) == 96.0
        assert len(candidate_sql) == 1
        assert "WHERE c.id IN (" in candidate_sql[0]

    # Uncommitted candidate & quarantine edits on active connection invalidate digest immediately, and rollback restores cleanliness
    uncommitted_read = {
        "id": None,
        "title": "Ephemeral Uncommitted Book",
        "author": "Nora K. Sterling",
        "isbn": "9780316509879",
    }
    with pytest.raises(RuntimeError, match="abort-uncommitted"):
        with transaction() as con:
            uncommitted_cid = int(
                con.execute(
                    "INSERT INTO candidates(title,author,genres,description,score,status,source_id,normalized_key) "
                    "VALUES('Translated Edition','Other Name','[\"fiction\"]','Synopsis',91.0,'recommended',?,'uncommitted::1')",
                    (source_id,),
                ).lastrowid
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status='quarantine',isbn13='9780316509879',"
                "isbn_verified=1,audit_version='candidate-quality-v6' WHERE candidate_id=?",
                (uncommitted_cid,),
            )
            # Quarantined quality ISBN must NOT match
            quarantined_match, _ = select_best_candidate_for_read_in_connection(
                con, uncommitted_read, read_time=None, day_precision=True
            )
            assert quarantined_match is None

            # Accepting candidate_quality inside same uncommitted transaction immediately enables match
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted' WHERE candidate_id=?",
                (uncommitted_cid,),
            )
            accepted_match, _ = select_best_candidate_for_read_in_connection(
                con, uncommitted_read, read_time=None, day_precision=True
            )
            assert accepted_match is not None
            assert int(accepted_match["id"]) == uncommitted_cid
            raise RuntimeError("abort-uncommitted")

    with transaction() as con:
        rolled_back_match, _ = select_best_candidate_for_read_in_connection(
            con, uncommitted_read, read_time=None, day_precision=True
        )
        assert rolled_back_match is None

    # Verify 8-entry LRU cap across 10 distinct SQLite databases
    first_db_key: str | None = None
    for db_idx in range(10):
        extra_db = tmp_path / f"lru_{db_idx}.db"
        monkeypatch.setattr(settings, "db", str(extra_db))
        initialize(seed_demo=False)
        with transaction() as con:
            if db_idx == 0:
                first_db_key = str(extra_db.resolve())
            src_id = con.execute("SELECT id FROM sources LIMIT 1").fetchone()[0]
            con.execute(
                "INSERT INTO candidates(title,author,genres,description,score,status,source_id,normalized_key) "
                "VALUES(?,?,'[\"fiction\"]','Synopsis',70.0,'recommended',?,?)",
                (f"LRU Book {db_idx}", f"LRU Author {db_idx}", src_id, f"lru::{db_idx}"),
            )
            found, _ = select_best_candidate_for_read_in_connection(
                con,
                {"id": None, "title": f"LRU Book {db_idx}", "author": f"LRU Author {db_idx}"},
                read_time=None,
                day_precision=True,
            )
            assert found is not None
        assert len(learning_mod._CANDIDATE_IDENTITY_CACHE) <= 8

    assert len(learning_mod._CANDIDATE_IDENTITY_CACHE) == 8
    assert first_db_key not in learning_mod._CANDIDATE_IDENTITY_CACHE


def test_inline_rating_edit_and_candidate_selection_latency_bounds(
    tmp_path: Path, monkeypatch
):
    import statistics
    import time
    from afterword_engine import learning as learning_mod
    from afterword_engine.learning import select_best_candidate_for_read_in_connection

    db_path = tmp_path / "scale_bounds.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)
    headers = authenticated_headers()
    client = TestClient(app, headers=headers)

    num_candidates = 2500
    num_reads = 5000
    with transaction() as con:
        source_id = con.execute("SELECT id FROM sources LIMIT 1").fetchone()[0]
        run_id = "run-scale-bounds-01"
        con.execute(
            "INSERT INTO recommendation_runs(id,policy,policy_version,candidate_count,created_at) "
            "VALUES(?,'adaptive','v1',?,'2026-08-01T00:00:00+00:00')",
            (run_id, num_candidates),
        )
        cids: list[int] = []
        for idx in range(num_candidates):
            cid = int(
                con.execute(
                    "INSERT INTO candidates(title,author,source_url,isbn13,isbn10,score,status,source_id,normalized_key) "
                    "VALUES(?,?,?,?,?,75.0,'recommended',?,?)",
                    (
                        f"Scale Catalog Work {idx}: A Collector's Novel",
                        f"Scale Writer {idx % 500}",
                        f"https://openlibrary.org/works/OL{500000 + idx}W",
                        f"9780005{idx:06d}",
                        "",
                        source_id,
                        f"scale-work-{idx}",
                    ),
                ).lastrowid
            )
            cids.append(cid)
        con.executemany(
            "UPDATE candidate_quality SET quality_status='accepted',openlibrary_work_id=?,"
            "work_id=?,provider='openlibrary',provider_id=?,isbn13=?,isbn_verified=1,"
            "audit_version='candidate-quality-v6' WHERE candidate_id=?",
            [
                (
                    f"/works/OL{500000 + idx}W",
                    f"/works/OL{500000 + idx}W",
                    f"/works/OL{500000 + idx}W",
                    f"9780005{idx:06d}",
                    cid,
                )
                for idx, cid in enumerate(cids)
            ],
        )
        con.executemany(
            "INSERT INTO recommendation_impressions(run_id,candidate_id,rank,score,propensity,presented_at) "
            "VALUES(?,?,?,82.0,0.5,'2026-08-02T00:00:00+00:00')",
            [(run_id, cid, idx + 1) for idx, cid in enumerate(cids[:30])],
        )
        con.executemany(
            "INSERT INTO reads(title,author,rating,read_at,source) VALUES(?,?,?,?,?)",
            [
                (
                    f"Archived Read {r}",
                    f"Archived Author {r % 1200}",
                    4.0,
                    "2026-08-10",
                    "goodreads_csv",
                )
                for r in range(num_reads)
            ],
        )
        con.executemany(
            "INSERT INTO recommendation_events(event_key,candidate_id,event_type,value,source,metadata) "
            "VALUES(?,?,?,?,?,?)",
            [
                (
                    f"manual-read:{cids[r % len(cids)]}:{r + 1:08d}"
                    if r < 200
                    else f"read:{r + 1:08d}",
                    cids[r % len(cids)],
                    "read",
                    4.0,
                    "read_import",
                    '{"read_source":"goodreads_csv","time_precision":"day"}',
                )
                for r in range(num_reads)
            ],
        )
        target_read_id = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) "
                "VALUES('Scale Catalog Work 7','Scale Writer 7',NULL,'2026-08-20','goodreads_csv')"
            ).lastrowid
        )
        target_read = dict(
            con.execute("SELECT * FROM reads WHERE id=?", (target_read_id,)).fetchone()
        )

    read_dt = datetime(2026, 8, 20, tzinfo=UTC)
    select_samples_ms: list[float] = []
    with transaction() as con:
        warm_cand, warm_imp = select_best_candidate_for_read_in_connection(
            con, target_read, read_time=read_dt, day_precision=True
        )
        assert warm_cand is not None and warm_imp is not None
        assert int(warm_cand["id"]) == cids[7]
        for _ in range(5):
            t0 = time.perf_counter()
            cand, imp = select_best_candidate_for_read_in_connection(
                con, target_read, read_time=read_dt, day_precision=True
            )
            select_samples_ms.append((time.perf_counter() - t0) * 1000.0)
            assert cand is not None and imp is not None

    assert statistics.median(select_samples_ms) < 120.0, select_samples_ms

    # Warm up HTTP route and measure inline date+rating reconciliation latency
    warmup = client.put(f"/api/reading-history/{target_read_id}", json={"rating": 5})
    assert warmup.status_code == 200
    real_parse = learning_mod.book_row_exact_and_prefix_match_keys
    warm_parses: list[int] = []

    def count_parses(item):
        warm_parses.append(1)
        return real_parse(item)

    monkeypatch.setattr(learning_mod, "book_row_exact_and_prefix_match_keys", count_parses)
    put_samples_ms: list[float] = []
    for idx in range(5):
        warm_parses.clear()
        t0 = time.perf_counter()
        resp = client.put(
            f"/api/reading-history/{target_read_id}",
            json={
                "rating": 4.5 if idx % 2 == 0 else 5,
                "read_at": f"2026-08-{20 + idx:02d}",
            },
        )
        put_samples_ms.append((time.perf_counter() - t0) * 1000.0)
        assert resp.status_code == 200
        assert len(warm_parses) == 1

    assert statistics.median(put_samples_ms) < 250.0, put_samples_ms


def test_reading_history_and_mark_read_expose_contributors_and_isbn(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "ratings-metadata.db"))
    monkeypatch.setattr(settings, "backup_dir", str(tmp_path / "backups"))
    initialize(seed_demo=False)
    headers = authenticated_headers()
    client = TestClient(app, headers=headers)
    token_resp = client.post(
        "/api/settings/api-tokens",
        json={"name": "metadata-cli", "scope": "read_write"},
    )
    assert token_resp.status_code == 200
    v1_client = TestClient(
        app,
        headers={"Authorization": f"Bearer {token_resp.json()['token']}"},
    )

    with transaction() as con:
        con.execute("DELETE FROM reads")
        con.execute("DELETE FROM candidates")
        source_id = con.execute("SELECT id FROM sources WHERE is_default=1 LIMIT 1").fetchone()[0]
        coauthored_read_id = con.execute(
            "INSERT INTO reads(title,author,additional_authors,isbn,rating,read_at,source) "
            "VALUES('Good Omens','Terry Pratchett','Neil Gaiman','9780060853983',4.5,'2026-07-01','goodreads_csv')"
        ).lastrowid
        plain_read_id = con.execute(
            "INSERT INTO reads(title,author,additional_authors,isbn,rating,read_at,source) "
            "VALUES('Piranesi','Susanna Clarke','','',5,'2026-07-02','manual')"
        ).lastrowid
        cand_existing_read_id = con.execute(
            "INSERT INTO candidates(title,author,isbn13,genres,description,score,status,source_id,normalized_key) "
            "VALUES('Good Omens','Terry Pratchett','9780060853983','[\"fantasy\"]','Apocalyptic comedy.',82,'saved',?,?)",
            (source_id, "good omens::terry pratchett"),
        ).lastrowid
        cand_new_read_id = con.execute(
            "INSERT INTO candidates(title,author,isbn13,genres,description,score,status,source_id,normalized_key) "
            "VALUES('The Talisman','Stephen King, Peter Straub','9781451697216','[\"fantasy\"]','Quest novel.',79,'saved',?,?)",
            (source_id, "the talisman::stephen king, peter straub"),
        ).lastrowid

    for api_client, prefix in ((client, "/api"), (v1_client, "/api/v1")):
        listed = api_client.get(f"{prefix}/reading-history")
        assert listed.status_code == 200
        by_id = {item["id"]: item for item in listed.json()}
        assert by_id[coauthored_read_id]["additional_authors"] == "Neil Gaiman"
        assert by_id[coauthored_read_id]["isbn"] == "9780060853983"
        assert by_id[plain_read_id]["additional_authors"] == ""
        assert by_id[plain_read_id]["isbn"] is None

    # Inline rating and completion-date edits preserve additional_authors and isbn across internal & v1 endpoints
    put_internal = client.put(
        f"/api/reading-history/{coauthored_read_id}",
        json={"rating": 4.75},
    )
    assert put_internal.status_code == 200
    assert put_internal.json()["additional_authors"] == "Neil Gaiman"
    assert put_internal.json()["isbn"] == "9780060853983"

    put_v1_date = v1_client.put(
        f"/api/v1/reading-history/{coauthored_read_id}",
        json={"read_at": "2026-07-15"},
    )
    assert put_v1_date.status_code == 200
    assert put_v1_date.json()["additional_authors"] == "Neil Gaiman"
    assert put_v1_date.json()["isbn"] == "9780060853983"

    # Marking a candidate read returns stored additional_authors and isbn on both /api and /api/v1
    mark_existing = client.post(
        f"/api/recommendations/{cand_existing_read_id}/read",
        json={"rating": 5},
    )
    assert mark_existing.status_code == 200
    mark_existing_body = mark_existing.json()
    assert mark_existing_body["read_id"] == coauthored_read_id
    assert mark_existing_body["additional_authors"] == "Neil Gaiman"
    assert mark_existing_body["isbn"] == "9780060853983"

    mark_new_v1 = v1_client.post(
        f"/api/v1/recommendations/{cand_new_read_id}/read",
        json={"rating": 4.25},
    )
    assert mark_new_v1.status_code == 200
    mark_new_body = mark_new_v1.json()
    assert mark_new_body["isbn"] == "9781451697216"
    assert mark_new_body["additional_authors"] == ""
