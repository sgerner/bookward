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
    token_resp = client.post("/api/settings/api-tokens", json={"name": "rating-cli"})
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
    other_token = profiles.create_profile_api_token(other_account["profile_id"], "other-cli")["token"]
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


def test_async_work_identity_and_read_metadata_jobs_attribute_newly_matched_reads(
    database, monkeypatch
):
    import afterword_engine.main as main_module

    with transaction() as con:
        con.execute("DELETE FROM jobs")
        source_id = con.execute("SELECT id FROM sources LIMIT 1").fetchone()[0]
        con.execute("UPDATE sources SET enabled=1 WHERE id=?", (source_id,))
        con.execute(
            "INSERT INTO recommendation_runs(id, policy, policy_version, candidate_count, metadata, created_at) "
            "VALUES('run-async', 'champion', 'v1', 2, '{}', '2026-01-01T10:00:00+00:00')"
        )

        # Candidate 1 matches only after read_work_identities resolves /works/OL7001W
        c_ol = int(
            con.execute(
                "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
                "VALUES('Original French Title','Jules Verne',74.0,'recommended',?,'async-ol')",
                (source_id,),
            ).lastrowid
        )
        con.execute(
            "INSERT OR REPLACE INTO candidate_quality(candidate_id,quality_status,quality_score,work_id,provider) "
            "VALUES(?,'accepted',1.0,'/works/OL7001W','openlibrary')",
            (c_ol,),
        )
        con.execute(
            "INSERT INTO recommendation_impressions(run_id,candidate_id,rank,score,propensity,presented_at) "
            "VALUES('run-async',?,1,74.0,1.0,'2026-01-01T10:00:00+00:00')",
            (c_ol,),
        )
        r_ol = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) "
                "VALUES('Twenty Thousand Leagues','J. Verne',5,'2026-03-01','goodreads_csv')"
            ).lastrowid
        )

        # Candidate 2 matches only after read_metadata resolves verified_work_id='/works/OL800200W'
        c_meta = int(
            con.execute(
                "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
                "VALUES('Solaris Polish Edition','Stanisław Lem',76.0,'recommended',?,'async-meta')",
                (source_id,),
            ).lastrowid
        )
        con.execute(
            "INSERT OR REPLACE INTO candidate_quality(candidate_id,quality_status,quality_score,work_id,provider) "
            "VALUES(?,'accepted',1.0,'/works/OL800200W','openlibrary')",
            (c_meta,),
        )
        con.execute(
            "INSERT INTO recommendation_impressions(run_id,candidate_id,rank,score,propensity,presented_at) "
            "VALUES('run-async',?,2,76.0,1.0,'2026-01-01T10:00:00+00:00')",
            (c_meta,),
        )
        r_meta = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source,openlibrary_lookup_attempted_at) "
                "VALUES('Solaris Classic','S. Lem',5,'2026-03-02','goodreads_csv','2026-03-02T00:00:00+00:00')"
            ).lastrowid
        )

    assert row("SELECT 1 FROM recommendation_outcomes WHERE read_id=?", (r_ol,)) is None
    assert row("SELECT 1 FROM recommendation_outcomes WHERE read_id=?", (r_meta,)) is None

    async def fake_refresh_read_work_identities():
        with transaction() as con:
            con.execute(
                "UPDATE reads SET openlibrary_work_id='/works/OL7001W', "
                "openlibrary_lookup_attempted_at='2026-03-03T00:01:00Z' WHERE id=?",
                (r_ol,),
            )
        return {"checked": 1, "matched": 1, "remaining": 0}

    async def fake_refresh_read_metadata():
        with transaction() as con:
            r_meta_hash = read_metadata_identity_hash(
                dict(con.execute("SELECT * FROM reads WHERE id=?", (r_meta,)).fetchone())
            )
            con.execute(
                "INSERT OR REPLACE INTO read_metadata("
                "read_id,verified_work_id,identity_provider,identity_provider_id,identity_hash,metadata_checked_at"
                ") VALUES(?,'/works/OL800200W','openlibrary','/works/OL800200W',?,'2026-03-03T00:05:00Z')",
                (r_meta, r_meta_hash),
            )
        return {"checked": 1, "updated": 1, "remaining": 0}

    monkeypatch.setattr(main_module, "refresh_read_work_identities", fake_refresh_read_work_identities)
    monkeypatch.setattr(main_module, "refresh_read_metadata", fake_refresh_read_metadata)

    asyncio.run(main_module.handle_job("read_work_identities"))
    ol_outcome = row(
        "SELECT o.*, i.candidate_id "
        "FROM recommendation_outcomes o "
        "JOIN recommendation_impressions i ON i.id = o.impression_id "
        "WHERE o.read_id=?",
        (r_ol,),
    )
    assert ol_outcome is not None
    assert int(ol_outcome["candidate_id"]) == c_ol
    assert ol_outcome["label_kind"] == "rating_positive"

    asyncio.run(main_module.handle_job("read_metadata"))
    meta_outcome = row(
        "SELECT o.*, i.candidate_id "
        "FROM recommendation_outcomes o "
        "JOIN recommendation_impressions i ON i.id = o.impression_id "
        "WHERE o.read_id=?",
        (r_meta,),
    )
    assert meta_outcome is not None
    assert int(meta_outcome["candidate_id"]) == c_meta
    assert meta_outcome["label_kind"] == "rating_positive"


def test_score_all_refreshes_saved_and_imported_shortlist_without_exposure_runs(database):
    headers = authenticated_headers()
    client = TestClient(app, headers=headers)
    with transaction() as con:
        source_id = con.execute("SELECT id FROM sources LIMIT 1").fetchone()[0]
        con.execute("UPDATE sources SET enabled=1 WHERE id=?", (source_id,))
        read_id = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) "
                "VALUES('Shortlist Anchor Read','Elena Rostova',NULL,'2026-03-01','goodreads_csv')"
            ).lastrowid
        )
        saved_cid = int(
            con.execute(
                "INSERT INTO candidates(title,author,description,score,status,source_id,normalized_key,genres) "
                "VALUES('Saved Companion Novel','Elena Rostova','Orbital botany and archive mystery',50.0,'saved',?,'saved-companion','[\"Science Fiction\"]')",
                (source_id,),
            ).lastrowid
        )
        imported_cid = int(
            con.execute(
                "INSERT INTO candidates(title,author,description,score,status,source_id,normalized_key,genres) "
                "VALUES('Imported Companion Novel','Elena Rostova','Deep space linguistics expedition',50.0,'imported',?,'imported-companion','[\"Science Fiction\"]')",
                (source_id,),
            ).lastrowid
        )
        for cid in (saved_cid, imported_cid):
            con.execute(
                "INSERT OR REPLACE INTO candidate_quality(candidate_id,quality_status,quality_score) "
                "VALUES(?,'accepted',0.9)",
                (cid,),
            )

    pool_count = row(
        "SELECT COUNT(*) count FROM candidates c "
        "JOIN sources s ON s.id=c.source_id "
        "JOIN candidate_quality q ON q.candidate_id=c.id "
        "WHERE c.status IN ('new','recommended','maybe_later') "
        "AND q.quality_status='accepted' AND s.enabled=1"
    )["count"]
    assert asyncio.run(score_all()) == pool_count
    runs_before = row("SELECT COUNT(*) count FROM recommendation_runs")["count"]
    initial_saved = {
        int(item["id"]): float(item["score"])
        for item in client.get("/api/recommendations?status=saved").json()
    }

    assert client.put(f"/api/reading-history/{read_id}", json={"rating": 5}).status_code == 200
    assert asyncio.run(score_all()) == pool_count
    high_saved = {
        int(item["id"]): item
        for item in client.get("/api/recommendations?status=saved").json()
    }
    assert high_saved[saved_cid]["status"] == "saved"
    assert high_saved[imported_cid]["status"] == "imported"
    assert float(high_saved[saved_cid]["score"]) > initial_saved[saved_cid]
    assert float(high_saved[imported_cid]["score"]) > initial_saved[imported_cid]

    assert client.put(f"/api/reading-history/{read_id}", json={"rating": 1}).status_code == 200
    assert asyncio.run(score_all()) == pool_count
    low_saved = {
        int(item["id"]): item
        for item in client.get("/api/recommendations?status=saved").json()
    }
    assert float(low_saved[saved_cid]["score"]) < float(high_saved[saved_cid]["score"])
    assert float(low_saved[imported_cid]["score"]) < float(high_saved[imported_cid]["score"])
    assert row("SELECT COUNT(*) count FROM recommendation_runs")["count"] == runs_before
    assert (
        row(
            "SELECT COUNT(*) count FROM scoring_batch_candidates WHERE candidate_id IN (?, ?)",
            (saved_cid, imported_cid),
        )["count"]
        == 0
    )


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


def test_score_all_refreshes_shortlist_multi_tracker_to_read_shelf_explanations(database):
    with transaction() as con:
        source_id = con.execute("SELECT id FROM sources LIMIT 1").fetchone()[0]
        con.execute("UPDATE sources SET enabled=1 WHERE id=?", (source_id,))
        con.execute(
            "INSERT INTO reads(title,author,rating,read_at,source) "
            "VALUES('The Left Hand of Darkness','Ursula K. Le Guin',5,'2026-01-10','goodreads_csv')"
        )
        saved_id = int(
            con.execute(
                "INSERT INTO candidates(title,author,score,status,source_id,normalized_key,explanation,score_batch_id) "
                "VALUES('The Dispossessed','Ursula K. Le Guin',50.0,'saved',?,'shortlist-sg',"
                "'[\"On your Goodreads to-read shelf\"]','prior-batch')",
                (source_id,),
            ).lastrowid
        )
        imported_id = int(
            con.execute(
                "INSERT INTO candidates(title,author,score,status,source_id,normalized_key,explanation) "
                "VALUES('Always Coming Home','Ursula K. Le Guin',50.0,'imported',?,'shortlist-combo','[]')",
                (source_id,),
            ).lastrowid
        )
        con.execute(
            "INSERT OR REPLACE INTO candidate_quality(candidate_id,quality_status,quality_score) "
            "VALUES(?,'accepted',1.0),(?,'accepted',1.0)",
            (saved_id, imported_id),
        )
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf,source,title,author) VALUES"
            "('to-read','storygraph_csv','The Dispossessed','Ursula K. Le Guin'),"
            "('to-read','goodreads_csv','Always Coming Home','Ursula K. Le Guin'),"
            "('to-read','storygraph_csv','Always Coming Home','Ursula K. Le Guin')"
        )

    asyncio.run(score_all())

    saved_row = row("SELECT status,explanation,score_batch_id FROM candidates WHERE id=?", (saved_id,))
    imported_row = row("SELECT status,explanation FROM candidates WHERE id=?", (imported_id,))
    assert saved_row["status"] == "saved"
    assert json.loads(saved_row["explanation"])[0] == "On your StoryGraph to-read shelf"
    assert "On your Goodreads to-read shelf" not in json.loads(saved_row["explanation"])
    assert saved_row["score_batch_id"] is None

    assert imported_row["status"] == "imported"
    assert (
        json.loads(imported_row["explanation"])[0]
        == "On your Goodreads and StoryGraph to-read shelves"
    )
    batch_shortlist = rows(
        "SELECT candidate_id FROM scoring_batch_candidates WHERE candidate_id IN (?,?)",
        (saved_id, imported_id),
    )
    assert batch_shortlist == []


def test_rating_edit_partial_date_edit_and_cross_edition_undo_preserve_live_and_archived_outcomes(
    database,
):
    import hashlib
    import zlib
    from afterword_engine.database import connect
    from afterword_engine.decision_evidence import (
        EVIDENCE_SCHEMA_VERSION,
        load_decision_evidence,
    )
    from afterword_engine.interaction_personalization import _latest_observations

    headers = authenticated_headers()
    client = TestClient(app, headers=headers)
    empty_payload = json.dumps(
        {
            "schema_version": EVIDENCE_SCHEMA_VERSION,
            "stage_inputs": {"impression_fatigue": {}, "llm_rerank": {}},
        }
    ).encode("utf-8")
    compressed_payload = zlib.compress(empty_payload)

    with transaction() as con:
        source_id = con.execute("SELECT id FROM sources LIMIT 1").fetchone()[0]
        con.execute("UPDATE sources SET enabled=1 WHERE id=?", (source_id,))
        con.execute(
            "INSERT INTO recommendation_runs("
            "id, policy, policy_version, candidate_count, metadata, created_at"
            ") VALUES('run-cross-ed', 'champion', 'v1', 2, '{}', '2026-01-10T10:00:00+00:00')"
        )
        con.execute(
            "INSERT INTO recommendation_run_evidence("
            "run_id, schema_version, capture_status, captured_at, payload_encoding, "
            "payload, payload_sha256, payload_bytes, vector_count"
            ") VALUES('run-cross-ed', ?, 'complete', '2026-01-10T10:00:00+00:00', 'zlib-json', ?, ?, ?, 0)",
            (
                EVIDENCE_SCHEMA_VERSION,
                compressed_payload,
                hashlib.sha256(empty_payload).hexdigest(),
                len(empty_payload),
            ),
        )
        exposed_cid = int(
            con.execute(
                "INSERT INTO candidates(title,author,score,status,source_id,normalized_key,genres) "
                "VALUES('Station Eleven: A Novel','Emily St. John Mandel',82.0,'recommended',?,'se-sub','[\"Literary\"]')",
                (source_id,),
            ).lastrowid
        )
        sibling_cid = int(
            con.execute(
                "INSERT INTO candidates(title,author,score,status,source_id,normalized_key,genres) "
                "VALUES('Station Eleven','Emily St. John Mandel',79.0,'recommended',?,'se-bare','[\"Literary\"]')",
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
        for cid in (exposed_cid, sibling_cid, unrated_partial_cid):
            con.execute(
                "INSERT OR REPLACE INTO candidate_quality(candidate_id,quality_status,quality_score) "
                "VALUES(?,'accepted',1.0)",
                (cid,),
            )
        con.execute(
            "INSERT INTO recommendation_impressions(run_id,candidate_id,rank,score,propensity,presented_at) "
            "VALUES('run-cross-ed',?,1,82.0,1.0,'2026-01-10T10:00:00+00:00')",
            (exposed_cid,),
        )
        read_id = int(
            con.execute(
                "INSERT INTO reads(title,author,rating,read_at,source) "
                "VALUES('Station Eleven','Emily St. John Mandel',NULL,'2026-03-01','goodreads_csv')"
            ).lastrowid
        )
        con.execute(
            "INSERT INTO recommendation_events("
            "event_key,candidate_id,event_type,value,source,occurred_at,metadata"
            ") VALUES('read:ancient-2017',?,'read',5.0,'read_import','2017',"
            "'{\"read_source\":\"goodreads_csv\",\"time_precision\":\"day\"}')",
            (unrated_partial_cid,),
        )

    # 1. Save then undo on the unexposed sibling edition
    fb_resp = client.post(
        f"/api/recommendations/{sibling_cid}/feedback",
        json={"action": "save"},
    )
    assert fb_resp.status_code == 200
    decision_id = int(fb_resp.json()["decision_id"])

    # 2. Inline rating edit (5 stars) attributes to exposed subtitle edition and records rated_at
    rate_resp = client.put(f"/api/reading-history/{read_id}", json={"rating": 5})
    assert rate_resp.status_code == 200

    ev_after_rate = row(
        "SELECT id,candidate_id,run_id,value,occurred_at,metadata "
        "FROM recommendation_events WHERE event_key=?",
        (f"read:{read_id:08d}",),
    )
    assert int(ev_after_rate["candidate_id"]) == exposed_cid
    assert ev_after_rate["run_id"] == "run-cross-ed"
    rated_at_ts = json.loads(ev_after_rate["metadata"])["rated_at"]
    assert rated_at_ts

    # 3. Partial completion-date edit ('2026/02' -> '2026-02', still after 2026-01-10 exposure)
    date_resp = client.put(
        f"/api/reading-history/{read_id}",
        json={"read_at": "2026/02", "timezone": "UTC"},
    )
    assert date_resp.status_code == 200
    assert date_resp.json()["read_at"] == "2026-02"

    # 4. Undo feedback on the sibling edition must not erase or invert the exposed edition's read outcome
    undo_resp = client.post(
        f"/api/recommendations/{sibling_cid}/undo",
        json={"decision_id": decision_id},
    )
    assert undo_resp.status_code == 200

    live_outcome = row(
        "SELECT o.label_kind,o.label,i.candidate_id,i.run_id "
        "FROM recommendation_outcomes o "
        "JOIN recommendation_impressions i ON i.id=o.impression_id "
        "WHERE o.read_id=?",
        (read_id,),
    )
    assert live_outcome is not None
    assert int(live_outcome["candidate_id"]) == exposed_cid
    assert live_outcome["run_id"] == "run-cross-ed"
    assert live_outcome["label_kind"] == "rating_positive"
    assert live_outcome["label"] == pytest.approx(1.0)

    ev_after_date = row(
        "SELECT occurred_at,metadata FROM recommendation_events WHERE event_key=?",
        (f"read:{read_id:08d}",),
    )
    assert ev_after_date["occurred_at"] == "2026-02"
    assert json.loads(ev_after_date["metadata"])["rated_at"] == rated_at_ts

    with connect() as con:
        archived = load_decision_evidence(con, "run-cross-ed")
        loaded_events = load_interaction_events(con)
    assert len(archived["outcomes"]) == 1
    assert archived["outcomes"][0]["candidate_id"] == exposed_cid
    assert archived["outcomes"][0]["label_kind"] == "rating_positive"
    assert archived["outcomes"][0]["label"] == pytest.approx(1.0)

    obs = _latest_observations(loaded_events, now=datetime(2026, 12, 3, tzinfo=UTC))
    obs_by_cid = {int(item["candidate_id"]): item for item in obs}
    assert obs_by_cid[exposed_cid]["label"] == pytest.approx(1.0)
    assert obs_by_cid[exposed_cid]["weight"] >= 0.80
    # Unedited '2017' partial-date read decays by its 2017 year (~9.9 years -> < 0.05 floor, pruned) rather than 1-year undated fallback
    assert unrated_partial_cid not in obs_by_cid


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
    token = client.post("/api/settings/api-tokens", json={"name": "clear-check"}).json()[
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
