import asyncio
from datetime import UTC, datetime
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


def test_inline_rating_and_date_edits_match_verified_work_subtitle_coauthor_isbn_and_rank_duplicates_with_bounded_impressions(
    database,
):
    from afterword_engine.learning import (
        _attribute_read_outcomes_in_connection,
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

        # 1. Subtitle prefix match + duplicate candidate ranking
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

        # 2. Co-author (additional_authors) match
        coauthor_cid = add_candidate(
            "This Is How You Lose the Time War",
            "Amal El-Mohtar",
            score=84.0,
            exposed_at="2026-08-05T12:00:00+00:00",
            rank=1,
        )

        # 3. ISBN13 match across translated/variant edition title (verified v6 quality ISBN wins; unverified v6 work-bag ISBN is ignored)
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

        # 4. Verified work ID match via read_metadata against decoupled candidate_quality.openlibrary_work_id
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

        # Insert unattributed reads (no recommendation_events or recommendation_outcomes yet)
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

        # Pre-bind default event_key read:{sub_read_id:08d} to a different candidate to verify 3-part collision key
        con.execute(
            "INSERT INTO recommendation_events(event_key,run_id,candidate_id,event_type,value,source,occurred_at,metadata) "
            "VALUES(?,NULL,?,'read',NULL,'read_import','2026-08-20','{\"read_source\":\"goodreads_csv\"}')",
            (f"read:{sub_read_id:08d}", sub_unexposed_id),
        )

    # Trace SQL during inline rating edit on sub_read_id to enforce bounded impression queries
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
            reconcile_read_outcomes_in_connection(con, sub_updated, read_at_updated=False)
        finally:
            con.set_trace_callback(None)

    # Only the 3 matched subtitle candidates were queried directly against recommendation_impressions
    import re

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
    assert all(
        "candidate_id=" in sql
        for sql in impression_queries
        if "FROM recommendation_impressions" in sql
    )
    sub_outcome = row("SELECT * FROM recommendation_outcomes WHERE read_id=?", (sub_read_id,))
    assert sub_outcome is not None
    sub_event = row("SELECT * FROM recommendation_events WHERE id=?", (sub_outcome["event_id"],))
    assert int(sub_event["candidate_id"]) == sub_exposed_best_id
    assert sub_event["event_key"] == f"read:{sub_read_id:08d}:{sub_exposed_best_id}"
    assert sub_outcome["label_kind"] == "rating_positive"
    assert int(sub_event["candidate_id"]) != sub_exposed_low_id

    # Inline sync_read_rating_in_connection on verified_work_id read attributes via read_metadata.verified_work_id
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
            sync_result = sync_read_rating_in_connection(con, verified_updated)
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
    verified_event = row(
        "SELECT * FROM recommendation_events WHERE id=?", (verified_outcome["event_id"],)
    )
    assert int(verified_event["candidate_id"]) == verified_work_cid

    # Inline completion-date edits via PUT /api/reading-history/{id} attribute co-author and ISBN matches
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
    assert coauthor_outcome["label_kind"] == "rating_positive"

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
    assert isbn_outcome["label_kind"] == "rating_positive"

    # Full _attribute_read_outcomes_in_connection produces zero drift over the inline-attributed outcomes
    outcomes_before = rows(
        "SELECT read_id,impression_id,event_id,label,label_kind,confidence "
        "FROM recommendation_outcomes ORDER BY read_id,id"
    )
    with transaction() as con:
        parity = _attribute_read_outcomes_in_connection(con)
    outcomes_after = rows(
        "SELECT read_id,impression_id,event_id,label,label_kind,confidence "
        "FROM recommendation_outcomes ORDER BY read_id,id"
    )
    assert parity["outcomes_created"] == 0
    assert parity["outcomes_updated"] == 0
    assert outcomes_after == outcomes_before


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

    # Create a recommendation exposure preceding dated_starter's completion date AND a matching read candidate
    with transaction() as con:
        source_id = con.execute("SELECT id FROM sources WHERE is_default=1 LIMIT 1").fetchone()[0]
        dated_cid = int(
            con.execute(
                "INSERT INTO candidates(title,author,genres,description,score,status,source_id,normalized_key) "
                "VALUES(?,?,'[\"speculative\"]','Starter candidate',88,'read',?,?)",
                (
                    dated_starter["title"],
                    dated_starter["author"],
                    source_id,
                    f"{dated_starter['title'].casefold()}::{dated_starter['author'].casefold()}::starter",
                ),
            ).lastrowid
        )
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',metadata_confidence=1.0 WHERE candidate_id=?",
            (dated_cid,),
        )
        run_id = "run-starter-demo-01"
        con.execute(
            "INSERT INTO recommendation_runs(id,policy,policy_version,candidate_count,created_at) "
            "VALUES(?,'adaptive','v1',5,'2026-07-01T00:00:00+00:00')",
            (run_id,),
        )
        imp_id = int(
            con.execute(
                "INSERT INTO recommendation_impressions("
                "run_id,candidate_id,rank,score,propensity,presented_at"
                ") VALUES(?,?,1,88.0,0.6,'2026-07-01T00:00:00+00:00')",
                (run_id, dated_cid),
            ).lastrowid
        )
        # Seed pre-existing demo event to verify $.read_source metadata rewrite
        ev_id = int(
            con.execute(
                "INSERT INTO recommendation_events(event_key,run_id,candidate_id,event_type,value,source,occurred_at,metadata) "
                "VALUES(?,?,?,'read',?,'read_import','2026-07-02T00:00:00+00:00','{\"read_source\":\"demo\",\"time_precision\":\"timestamp\"}')",
                (f"read:{int(dated_starter['id']):08d}", run_id, dated_cid, float(dated_starter["rating"])),
            ).lastrowid
        )
        con.execute(
            "INSERT INTO recommendation_outcomes(impression_id,event_id,read_id,label,label_kind,confidence,attributed_at) "
            "VALUES(?,?,?,1.0,'rating_positive',1.0,'2026-07-02T00:00:00+00:00')",
            (imp_id, ev_id, int(dated_starter["id"])),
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

    # 1. Customize first starter read via rating edit
    r_resp = client.put(f"/api/reading-history/{rated_starter['id']}", json={"rating": 3})
    assert r_resp.status_code == 200
    assert r_resp.json()["id"] == int(rated_starter["id"])
    assert r_resp.json()["source"] == "manual_history"
    assert r_resp.json()["rating"] == 3

    # 2. Customize second starter read via completion-date edit
    d_resp = client.put(
        f"/api/reading-history/{dated_starter['id']}",
        json={"read_at": "2026-07-15"},
    )
    assert d_resp.status_code == 200
    assert d_resp.json()["id"] == int(dated_starter["id"])
    assert d_resp.json()["source"] == "manual_history"
    assert d_resp.json()["read_at"] == "2026-07-15"

    ev_meta = json.loads(
        row("SELECT metadata FROM recommendation_events WHERE id=?", (ev_id,))["metadata"]
    )
    assert ev_meta["read_source"] == "manual_history"

    # Trigger purge #1: Mark Read on another candidate
    mark_resp = client.post(f"/api/recommendations/{mark_read_cid}/read", json={"rating": 4})
    assert mark_resp.status_code == 200

    # Untouched demo reads are purged; customized starter reads keep their exact primary keys, fields, candidate read status, and outcomes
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
        assert r1["rating"] == 3
        assert r2 is not None and int(r2["id"]) == int(dated_starter["id"])
        assert r2["source"] == "manual_history"
        assert r2["read_at"] == "2026-07-15"
        assert row("SELECT status FROM candidates WHERE id=?", (dated_cid,))["status"] == "read"
        outcome = row("SELECT * FROM recommendation_outcomes WHERE read_id=?", (dated_starter["id"],))
        assert outcome is not None
        assert outcome["label_kind"] == "rating_positive"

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
    assert asyncio.run(
        import_goodreads_rss("https://www.goodreads.com/review/list_rss/12345?shelf=read")
    ) == 1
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
