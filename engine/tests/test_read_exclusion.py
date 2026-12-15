import asyncio
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from afterword_engine import database as db_module
from afterword_engine import ingestion, main
from afterword_engine.associations import select_seed_reads
from afterword_engine.config import settings
from afterword_engine.database import (
    MIGRATIONS,
    READS_EXCLUDE_FROM_RECOMMENDATIONS_MIGRATION_VERSION,
    connect,
    initialize,
    row,
    transaction,
)
from afterword_engine.identity import ReadIdentityIndex
from afterword_engine.ingestion import import_csv, import_goodreads_rss
from afterword_engine.scoring import _filter_rated_reads
from auth_helpers import authenticated_headers


@pytest.fixture
def exclusion_db(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "exclusion.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    initialize(seed_demo=False)
    return tmp_path / "exclusion.db"


def test_migration_52_adds_exclude_from_recommendations_with_zero_data_loss(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "upgrade52.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    full_migrations = list(MIGRATIONS)
    monkeypatch.setattr(
        db_module,
        "MIGRATIONS",
        [
            entry
            for entry in full_migrations
            if entry[0] < READS_EXCLUDE_FROM_RECOMMENDATIONS_MIGRATION_VERSION
        ],
    )
    initialize(seed_demo=False)

    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source, review) "
            "VALUES('Piranesi', 'Susanna Clarke', 5, '2025-01-10', 'manual', 'Beloved')"
        )
        cols_before = {
            str(col[1]) for col in con.execute("PRAGMA table_info(reads)").fetchall()
        }
    assert "exclude_from_recommendations" not in cols_before

    monkeypatch.setattr(
        db_module,
        "MIGRATIONS",
        [
            entry
            for entry in full_migrations
            if entry[0] <= READS_EXCLUDE_FROM_RECOMMENDATIONS_MIGRATION_VERSION
        ],
    )
    initialize(seed_demo=False)
    # Re-running initialize must be idempotent.
    initialize(seed_demo=False)

    with connect() as con:
        cols_after = {
            str(col[1]) for col in con.execute("PRAGMA table_info(reads)").fetchall()
        }
    assert "exclude_from_recommendations" in cols_after

    preserved = row("SELECT * FROM reads WHERE title='Piranesi'")
    assert preserved is not None
    assert preserved["rating"] == 5
    assert preserved["read_at"] == "2025-01-10"
    assert preserved["review"] == "Beloved"
    assert preserved["exclude_from_recommendations"] == 0


def test_filter_rated_reads_and_select_seed_reads_omit_excluded_while_read_identity_keeps_them():
    reads = [
        {
            "id": 1,
            "title": "Piranesi",
            "author": "Susanna Clarke",
            "rating": 5,
            "read_at": "2025-02-01",
            "exclude_from_recommendations": 0,
        },
        {
            "id": 2,
            "title": "Clean Code",
            "author": "Robert C. Martin",
            "rating": 5,
            "read_at": "2025-03-01",
            "exclude_from_recommendations": 1,
        },
        {
            "id": 3,
            "title": "Unrated Manual",
            "author": "Jane Doe",
            "rating": None,
            "read_at": None,
            "exclude_from_recommendations": 1,
        },
    ]

    rated = _filter_rated_reads(reads)
    assert [item["title"] for item in rated] == ["Piranesi"]

    seeds = select_seed_reads(reads)
    assert [item["title"] for item in seeds] == ["Piranesi"]

    identity_index = ReadIdentityIndex.from_reads(reads)
    assert identity_index.matches({"title": "Clean Code", "author": "Robert C. Martin"})
    assert identity_index.matches({"title": "Unrated Manual", "author": "Jane Doe"})
    assert identity_index.matches({"title": "Piranesi", "author": "Susanna Clarke"})


def test_profile_rater_inputs_and_publication_year_checks_skip_excluded_reads(
    exclusion_db,
):
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(id, title, author, rating, source, exclude_from_recommendations) "
            "VALUES(1, 'Active Favorite', 'Author A', 5, 'manual', 0)"
        )
        con.execute(
            "INSERT INTO reads(id, title, author, rating, source, exclude_from_recommendations) "
            "VALUES(2, 'Excluded Outlier', 'Author B', 5, 'manual', 1)"
        )

    _config, rated_reads, _embeddings = main._load_reading_history_rater_inputs()
    assert [int(item["id"]) for item in rated_reads] == [1]

    pub_years = main._rated_publication_years()
    assert list(pub_years.keys()) == [1]

    identity_index, _projected = main._load_recommendation_read_context()
    assert identity_index.matches({"title": "Excluded Outlier", "author": "Author B"})


def test_reading_history_api_toggles_exclusion_preserves_fields_and_queues_score(
    exclusion_db, monkeypatch
):
    cleared_profiles: list[str] = []
    monkeypatch.setattr(
        main,
        "clear_llm_rerank_cache",
        lambda profile_id: cleared_profiles.append(profile_id),
    )

    with transaction() as con:
        con.execute(
            "INSERT INTO reads(id, title, author, rating, read_at, source, review) "
            "VALUES(10, 'Work Handbook', 'Tech Author', 5, '2025-04-12', 'manual', 'Useful reference')"
        )
        con.execute(
            "INSERT INTO reads(id, title, author, rating, read_at, source, review) "
            "VALUES(11, 'Unrated Gift', 'Gift Author', NULL, NULL, 'manual', '')"
        )

    with TestClient(main.app) as client:
        headers = authenticated_headers()

        listing = client.get("/api/reading-history", headers=headers)
        assert listing.status_code == 200
        by_id = {entry["id"]: entry for entry in listing.json()}
        assert by_id[10]["exclude_from_recommendations"] is False
        assert by_id[11]["exclude_from_recommendations"] is False

        # Reject non-boolean payloads
        bad = client.put(
            "/api/reading-history/10",
            headers=headers,
            json={"exclude_from_recommendations": "yes"},
        )
        assert bad.status_code == 422

        # Exclude rated book: preserves rating, read_at, review; clears rerank cache; queues score job
        excluded_resp = client.put(
            "/api/reading-history/10",
            headers=headers,
            json={"exclude_from_recommendations": True},
        )
        assert excluded_resp.status_code == 200
        excluded_body = excluded_resp.json()
        assert excluded_body["exclude_from_recommendations"] is True
        assert excluded_body["rating"] == 5
        assert excluded_body["read_at"] == "2025-04-12"
        assert excluded_body["review"] == "Useful reference"
        assert excluded_body["job_id"]
        assert cleared_profiles

        queued_job = row("SELECT kind, status FROM jobs WHERE id=?", (excluded_body["job_id"],))
        assert queued_job == {"kind": "score", "status": "queued"}

        # Exclude an unrated book, then rate it later -> exclusion remains True
        excl_unrated = client.put(
            "/api/reading-history/11",
            headers=headers,
            json={"exclude_from_recommendations": True},
        )
        assert excl_unrated.status_code == 200
        assert excl_unrated.json()["exclude_from_recommendations"] is True

        rate_later = client.put(
            "/api/reading-history/11",
            headers=headers,
            json={"rating": 5},
        )
        assert rate_later.status_code == 200
        assert rate_later.json()["rating"] == 5
        assert rate_later.json()["exclude_from_recommendations"] is True

        # Re-include book 10
        reinclude = client.put(
            "/api/reading-history/10",
            headers=headers,
            json={"exclude_from_recommendations": False},
        )
        assert reinclude.status_code == 200
        assert reinclude.json()["exclude_from_recommendations"] is False
        assert reinclude.json()["job_id"]


def test_goodreads_csv_and_rss_reimports_preserve_exclude_from_recommendations(
    exclusion_db, monkeypatch
):
    csv_initial = (
        "Book Id,Title,Author,ISBN13,My Rating,Date Read,Exclusive Shelf\n"
        '1,Piranesi,Susanna Clarke,="9781635575637",5,2024/11/18,read\n'
    ).encode("utf-8")
    assert import_csv(csv_initial) == {"imported": 1, "source": "goodreads_csv"}

    with transaction() as con:
        con.execute(
            "UPDATE reads SET exclude_from_recommendations = 1 WHERE title = 'Piranesi'"
        )

    csv_reimport = (
        "Book Id,Title,Author,ISBN13,My Rating,Date Read,Exclusive Shelf\n"
        '1,Piranesi,Susanna Clarke,="9781635575637",4,2024/11/19,read\n'
    ).encode("utf-8")
    assert import_csv(csv_reimport) == {"imported": 1, "source": "goodreads_csv"}

    after_csv = row("SELECT rating, exclude_from_recommendations FROM reads WHERE title='Piranesi'")
    assert after_csv is not None
    assert after_csv["rating"] == 4
    assert after_csv["exclude_from_recommendations"] == 1

    rss_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0">
      <channel>
        <title>Goodreads Read Shelf</title>
        <item>
          <title><![CDATA[Piranesi]]></title>
          <author_name><![CDATA[Susanna Clarke]]></author_name>
          <isbn><![CDATA[9781635575637]]></isbn>
          <user_rating>5</user_rating>
          <user_read_at>Tue, 20 Nov 2024 00:00:00 +0000</user_read_at>
          <user_shelves>read</user_shelves>
        </item>
      </channel>
    </rss>
    """

    async def fake_fetch_bytes(_url, **_kwargs):
        return rss_xml, "application/rss+xml"

    monkeypatch.setattr(ingestion, "fetch_bytes", fake_fetch_bytes)
    rss_imported = asyncio.run(
        import_goodreads_rss(
            "https://www.goodreads.com/review/list_rss/12345?shelf=read"
        )
    )
    assert rss_imported == 1

    after_rss = row("SELECT rating, exclude_from_recommendations FROM reads WHERE title='Piranesi'")
    assert after_rss is not None
    assert after_rss["rating"] == 5
    assert after_rss["exclude_from_recommendations"] == 1


def _insert_candidate_for_exclusion_test(
    con,
    *,
    title: str,
    author: str,
    genres: list[str],
    status: str = "recommended",
) -> int:
    import json

    source_row = con.execute("SELECT id FROM sources LIMIT 1").fetchone()
    if source_row is None:
        source_id = int(
            con.execute(
                "INSERT INTO sources(name, url, kind, enabled, is_default, weight) "
                "VALUES('Test Source', 'https://example.com/feed', 'rss', 1, 0, 1.0)"
            ).lastrowid
        )
    else:
        source_id = int(source_row["id"])
    cid = int(
        con.execute(
            "INSERT INTO candidates("
            "title, author, description, genres, status, score, normalized_key, source_id"
            ") VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
            (
                title,
                author,
                f"Description for {title}",
                json.dumps(genres),
                status,
                70.0,
                f"{title.casefold()} {author.casefold()}",
                source_id,
            ),
        ).lastrowid
    )
    con.execute(
        "INSERT OR REPLACE INTO candidate_quality(candidate_id, quality_status, quality_score) "
        "VALUES(?, 'accepted', 0.9)",
        (cid,),
    )
    return cid


def test_load_interaction_events_annotates_excluded_reads_and_personalization_ignores_them(
    exclusion_db,
):
    from datetime import UTC, datetime

    from afterword_engine.interaction_personalization import (
        load_interaction_events,
        personalize_recommendations,
    )

    now = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    now_iso = now.isoformat()
    author = "Outlier Specialist"
    subject = "Industrial Logistics"

    with transaction() as con:
        run_id = "run-exclusion-test"
        con.execute(
            "INSERT INTO recommendation_runs(id, policy, policy_version, candidate_count, created_at) "
            "VALUES(?, 'test', '1', 1, ?)",
            (run_id, now_iso),
        )
        # Create 8 excluded 5-star reads linked via all three linkage patterns
        # (recommendation_outcomes.read_id, read:{id}, read:{id}:{cid}, manual-read:{cid}:{id})
        # so that if exclusion were ignored, personalization would produce a clear score lift.
        outlier_titles = [
            "Alpha Freight Systems",
            "Bravo Warehouse Design",
            "Charlie Supply Chains",
            "Delta Port Routing",
            "Echo Inventory Control",
            "Foxtrot Cargo Operations",
            "Golf Fleet Scheduling",
            "Hotel Rail Terminals",
        ]
        for idx, title in enumerate(outlier_titles, start=1):
            rid = int(
                con.execute(
                    "INSERT INTO reads(title, author, rating, read_at, source, exclude_from_recommendations) "
                    "VALUES(?, ?, 5, '2026-11-20', 'manual', 1)",
                    (title, author),
                ).lastrowid
            )
            cid = _insert_candidate_for_exclusion_test(
                con,
                title=title,
                author=author,
                genres=[subject],
                status="read",
            )
            if idx == 1:
                event_key = f"opaque-outcome-link-{idx}"
            elif idx == 2:
                event_key = f"read:{rid:08d}"
            elif idx == 3:
                event_key = f"read:{rid:08d}:{cid}"
            else:
                event_key = f"manual-read:{cid}:{rid:08d}"
            ev_id = int(
                con.execute(
                    "INSERT INTO recommendation_events("
                    "event_key, candidate_id, event_type, value, source, occurred_at"
                    ") VALUES(?, ?, 'read', 5.0, 'test', ?)",
                    (event_key, cid, now_iso),
                ).lastrowid
            )
            if idx == 1:
                imp_id = int(
                    con.execute(
                        "INSERT INTO recommendation_impressions("
                        "run_id, candidate_id, rank, score, propensity, presented_at"
                        ") VALUES(?, ?, 1, 70.0, 1.0, ?)",
                        (run_id, cid, now_iso),
                    ).lastrowid
                )
                con.execute(
                    "INSERT INTO recommendation_outcomes("
                    "impression_id, event_id, read_id, label, label_kind, confidence, attributed_at"
                    ") VALUES(?, ?, ?, 1.0, 'read_rating', 1.0, ?)",
                    (imp_id, ev_id, rid, now_iso),
                )

        # Also add one non-excluded read and one malformed/non-ASCII event_key read
        kept_rid = int(
            con.execute(
                "INSERT INTO reads(title, author, rating, read_at, source, exclude_from_recommendations) "
                "VALUES('Kept Book', 'Kept Author', 4, '2026-11-21', 'manual', 0)"
            ).lastrowid
        )
        kept_cid = _insert_candidate_for_exclusion_test(
            con,
            title="Kept Book",
            author="Kept Author",
            genres=["Literary Fiction"],
            status="read",
        )
        con.execute(
            "INSERT INTO recommendation_events(event_key, candidate_id, event_type, value, source, occurred_at) "
            "VALUES(?, ?, 'read', 4.0, 'test', ?)",
            (f"read:{kept_rid:08d}", kept_cid, now_iso),
        )
        # Non-ASCII digit and oversized integer event_keys must safely parse as unlinked (False).
        odd_cid = _insert_candidate_for_exclusion_test(
            con,
            title="Odd Key Book",
            author="Odd Author",
            genres=["History"],
            status="read",
        )
        con.execute(
            "INSERT INTO recommendation_events(event_key, candidate_id, event_type, value, source, occurred_at) "
            "VALUES(?, ?, 'read', 5.0, 'test', ?)",
            ("read:١٢٣", odd_cid, now_iso),
        )
        con.execute(
            "INSERT INTO recommendation_events(event_key, candidate_id, event_type, value, source, occurred_at) "
            "VALUES(?, ?, 'read', 5.0, 'test', ?)",
            (f"manual-read:1:{(1 << 80)}", odd_cid, now_iso),
        )

    events = load_interaction_events()
    by_title = {ev["title"]: ev for ev in events}
    for title in outlier_titles:
        assert by_title[title]["exclude_from_recommendations"] is True
    assert by_title["Kept Book"]["exclude_from_recommendations"] is False
    assert by_title["Odd Key Book"]["exclude_from_recommendations"] is False

    target_candidate = {
        "id": 999,
        "title": "India Maritime Logistics",
        "author": author,
        "genres": [subject],
        "status": "recommended",
        "metadata_confidence": 1.0,
        "score": 60.0,
        "explanation": [],
    }
    background_rejects = [
        {
            "id": 9000 + idx,
            "candidate_id": 9000 + idx,
            "event_type": "reject",
            "value": None,
            "occurred_at": now_iso,
            "title": f"Unrelated Rejected Book {idx}",
            "author": f"Other Author {idx}",
            "genres": ["Unrelated Subject"],
            "description": "",
            "release_date": None,
            "metadata": None,
        }
        for idx in range(1, 7)
    ]
    outlier_title_set = set(outlier_titles)
    # First prove the same 8 reads WOULD lift the candidate if not excluded.
    unexcluded_events = [
        *background_rejects,
        *[
            {**ev, "exclude_from_recommendations": False}
            for ev in events
            if ev["title"] in outlier_title_set
        ],
    ]
    lifted, _lifted_meta = personalize_recommendations(
        [dict(target_candidate)],
        unexcluded_events,
        now=now,
    )
    assert lifted[0]["score"] > 60.0
    assert any(
        author in reason or subject.lower() in reason.lower()
        for reason in lifted[0]["explanation"]
    )

    # With exclusion honored, the excluded reads produce zero delta and no explanation.
    excluded_only_events = [
        *background_rejects,
        *[ev for ev in events if ev["title"] in outlier_title_set],
    ]
    neutralized, _neutralized_meta = personalize_recommendations(
        [dict(target_candidate)],
        excluded_only_events,
        now=now,
    )
    assert neutralized[0]["score"] == pytest.approx(60.0)
    assert neutralized[0]["explanation"] == []


def test_excluded_read_neutralizes_earlier_save_and_librarr_import_in_personalization_and_reranker(
    exclusion_db,
):
    from datetime import UTC, datetime

    from afterword_engine.interaction_personalization import (
        _latest_observations,
        load_interaction_events,
        personalize_recommendations,
    )
    from afterword_engine.llm_reranker import _build_rerank_prompt_data

    now = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    author = "Superseded Author"
    subject = "Superseded Subject"

    with transaction() as con:
        for idx in range(1, 9):
            prior_action = "save" if idx % 2 == 1 else "librarr_import"
            title = f"Superseded Book {idx}"
            cid = _insert_candidate_for_exclusion_test(
                con,
                title=title,
                author=author,
                genres=[subject],
                status="read",
            )
            rid = int(
                con.execute(
                    "INSERT INTO reads(title, author, rating, read_at, source, exclude_from_recommendations) "
                    "VALUES(?, ?, 5, '2026-11-25', 'manual', 1)",
                    (title, author),
                ).lastrowid
            )
            con.execute(
                "INSERT INTO recommendation_events(event_key, candidate_id, event_type, value, source, occurred_at) "
                "VALUES(?, ?, ?, NULL, 'test', '2026-11-10T10:00:00+00:00')",
                (f"{prior_action}:{cid}", cid, prior_action),
            )
            con.execute(
                "INSERT INTO recommendation_events(event_key, candidate_id, event_type, value, source, occurred_at) "
                "VALUES(?, ?, 'read', 5.0, 'test', '2026-11-25T10:00:00+00:00')",
                (f"read:{rid:08d}:{cid}", cid),
            )

    with connect() as con:
        events = load_interaction_events(con)
        read_rows, llm_events = main._load_llm_rerank_inputs(con, events)

    # _latest_observations must neutralize all 8 works (no positive observation from earlier saves/imports).
    observations = _latest_observations(events, now=now)
    assert observations == []

    # personalize_recommendations must produce zero lift from those neutralized works.
    candidate = {
        "id": 1001,
        "title": "New Work by Superseded Author",
        "author": author,
        "genres": [subject],
        "status": "recommended",
        "score": 55.0,
        "explanation": [],
    }
    personalized, _personalized_meta = personalize_recommendations(
        [dict(candidate)], events, now=now
    )
    assert personalized[0]["score"] == pytest.approx(55.0)
    assert personalized[0]["explanation"] == []

    # _load_llm_rerank_inputs must preserve exclude_from_recommendations on llm_events.
    read_llm_events = [ev for ev in llm_events if ev["event_type"] == "read"]
    assert len(read_llm_events) == 8
    assert all(ev["exclude_from_recommendations"] is True for ev in read_llm_events)

    # _build_rerank_prompt_data must surface neither the excluded reads nor the earlier saves/imports.
    _messages, payload, _count = _build_rerank_prompt_data(
        read_rows,
        [candidate],
        interaction_events=llm_events,
    )
    assert payload["rated_reads_liked"] == []
    assert payload["rated_reads_disliked"] == []
    assert payload["recent_discovery_saved_books"] == []
    assert payload["recent_discovery_acquired_books"] == []


def test_llm_reranker_prompt_omits_excluded_reads_and_cache_key_partitions_toggle():
    from afterword_engine.llm_reranker import _build_cache_key, _build_rerank_prompt_data

    reads = [
        {
            "id": 1,
            "title": "Included Five Star",
            "author": "Author One",
            "rating": 5.0,
            "read_at": "2026-11-01",
            "exclude_from_recommendations": 0,
        },
        {
            "id": 2,
            "title": "Excluded Five Star",
            "author": "Author Two",
            "rating": 5.0,
            "read_at": "2026-11-02",
            "exclude_from_recommendations": 1,
        },
        {
            "id": 3,
            "title": "Excluded One Star",
            "author": "Author Three",
            "rating": 1.0,
            "read_at": "2026-11-03",
            "exclude_from_recommendations": 1,
        },
    ]
    interaction_events = [
        # Unannotated read event matching Excluded Five Star in `reads`: must be blocked by seen_reads.
        {
            "id": 10,
            "candidate_id": 100,
            "event_type": "read",
            "value": 5.0,
            "occurred_at": "2026-11-02T10:00:00+00:00",
            "title": "Excluded Five Star",
            "author": "Author Two",
        },
        # Excluded read event only present in interaction_events (5-star and 1-star).
        {
            "id": 11,
            "candidate_id": 101,
            "event_type": "read",
            "value": 5.0,
            "occurred_at": "2026-11-04T10:00:00+00:00",
            "title": "Event Excluded Like",
            "author": "Author Four",
            "exclude_from_recommendations": True,
        },
        {
            "id": 12,
            "candidate_id": 102,
            "event_type": "read",
            "value": 1.0,
            "occurred_at": "2026-11-05T10:00:00+00:00",
            "title": "Event Excluded Dislike",
            "author": "Author Five",
            "exclude_from_recommendations": True,
        },
        # Included read event in interaction_events.
        {
            "id": 13,
            "candidate_id": 103,
            "event_type": "read",
            "value": 1.0,
            "occurred_at": "2026-11-06T10:00:00+00:00",
            "title": "Included One Star Event",
            "author": "Author Six",
            "exclude_from_recommendations": False,
        },
    ]
    candidates = [
        {"id": 500, "title": "Candidate Book", "author": "Candidate Author", "score": 80.0}
    ]

    _messages, payload, _count = _build_rerank_prompt_data(
        reads,
        candidates,
        interaction_events=interaction_events,
    )
    assert [item["title"] for item in payload["rated_reads_liked"]] == ["Included Five Star"]
    assert [item["title"] for item in payload["rated_reads_disliked"]] == [
        "Included One Star Event"
    ]

    base_cache_kwargs = {
        "profile_scope": "profile:default",
        "url": "https://api.openai.com/v1/chat/completions",
        "model": "gpt-4.1-mini",
        "mode": "active",
        "top_k": 24,
        "max_delta": 8.0,
        "messages": _messages,
        "reads": [dict(r) for r in reads],
        "candidates": candidates,
        "interaction_events": [dict(ev) for ev in interaction_events],
        "restore_epoch": 1,
    }
    key_initial = _build_cache_key(**base_cache_kwargs)

    toggled_reads = [dict(r) for r in reads]
    toggled_reads[1]["exclude_from_recommendations"] = 0
    key_reads_toggled = _build_cache_key(**{**base_cache_kwargs, "reads": toggled_reads})
    assert key_reads_toggled != key_initial

    toggled_events = [dict(ev) for ev in interaction_events]
    toggled_events[1]["exclude_from_recommendations"] = False
    key_events_toggled = _build_cache_key(
        **{**base_cache_kwargs, "interaction_events": toggled_events}
    )
    assert key_events_toggled != key_initial


def test_excluded_read_remains_suppressed_from_recommended_slate(exclusion_db):
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source, exclude_from_recommendations) "
            "VALUES('Already Read Outlier', 'Outlier Author', 5, '2026-10-01', 'manual', 1)"
        )
        _insert_candidate_for_exclusion_test(
            con,
            title="Already Read Outlier",
            author="Outlier Author",
            genres=["Fiction"],
            status="recommended",
        )
        _insert_candidate_for_exclusion_test(
            con,
            title="Unread Candidate",
            author="Fresh Author",
            genres=["Fiction"],
            status="recommended",
        )

    with connect() as con:
        read_index, _projected = main._load_recommendation_read_context(con)
        assert read_index.matches({"title": "Already Read Outlier", "author": "Outlier Author"})
        slate = main.recommendation_list(con, status="recommended", limit=10)
    assert [item["title"] for item in slate] == ["Unread Candidate"]


def test_scoring_evidence_read_fields_and_offline_scripts_honor_exclusions(tmp_path: Path):
    import base64
    import importlib.util

    import numpy as np

    from afterword_engine import scoring_evidence
    from afterword_engine.embeddings import content_hash
    from afterword_engine.scoring import document

    assert "exclude_from_recommendations" in scoring_evidence.READ_FIELDS

    # Load offline script modules directly
    scripts_dir = Path(__file__).parents[1] / "scripts"

    def _load_script(name: str):
        spec = importlib.util.spec_from_file_location(name, scripts_dir / f"{name}.py")
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    audit_pipeline = _load_script("audit_production_pipeline")
    evaluate_ranking = _load_script("evaluate_ranking")
    era_gate = _load_script("audit_publication_era_gate")

    # 1. audit_production_pipeline: preserves flag, defaults legacy snapshots to 0,
    #    filters excluded rated reads, and keeps excluded reads in ReadIdentityIndex.
    snapshot = {
        "sources": [{"id": 1, "name": "Feed", "enabled": 1, "weight": 1.0}],
        "reads": [
            {"id": 1, "title": "Legacy Kept Read", "author": "Author A", "rating": 5},
            {
                "id": 2,
                "title": "Excluded Outlier Read",
                "author": "Author B",
                "rating": 5,
                "exclude_from_recommendations": 1,
            },
        ],
        "candidates": [
            {
                "id": 10,
                "title": "Excluded Outlier Read",
                "author": "Author B",
                "source_id": 1,
                "status": "recommended",
                "score": 80.0,
            },
            {
                "id": 11,
                "title": "Eligible Candidate",
                "author": "Author C",
                "source_id": 1,
                "status": "recommended",
                "score": 75.0,
            },
        ],
        "candidate_quality": [
            {"candidate_id": 10, "quality_status": "accepted", "quality_score": 0.9},
            {"candidate_id": 11, "quality_status": "accepted", "quality_score": 0.9},
        ],
    }
    with audit_pipeline._fixture_connection(snapshot) as con:
        all_rows = {
            int(r["id"]): dict(r)
            for r in con.execute("SELECT * FROM reads ORDER BY id").fetchall()
        }
        assert all_rows[1]["exclude_from_recommendations"] == 0
        assert all_rows[2]["exclude_from_recommendations"] == 1
        rated = [
            dict(r)
            for r in con.execute(
                "SELECT * FROM reads WHERE rating > 0 AND rating <= 5 "
                "AND COALESCE(exclude_from_recommendations, 0) = 0 ORDER BY id"
            ).fetchall()
        ]
        assert [int(r["id"]) for r in rated] == [1]
        eligible = audit_pipeline._score_eligible_candidates(con)
        assert [int(c["id"]) for c in eligible] == [11]

    # 2. evaluate_ranking.prepare: skips and counts excluded reads, defaults legacy reads to included.
    vec = np.array([1.0, 0.0], dtype=np.float32)
    eval_reads = [
        {"id": 1, "title": "Eval Legacy 1", "author": "A1", "rating": 5, "read_at": "2024-01-01"},
        {"id": 2, "title": "Eval Legacy 2", "author": "A2", "rating": 4, "read_at": "2024-02-01"},
        {
            "id": 3,
            "title": "Eval Excluded",
            "author": "A3",
            "rating": 5,
            "read_at": "2024-03-01",
            "exclude_from_recommendations": 1,
        },
    ]
    eval_data = {
        "reads": eval_reads,
        "read_metadata": [],
        "embeddings": [
            {
                "entity_type": "read",
                "entity_id": item["id"],
                "backend": "test",
                "model": "test",
                "vector": vec.tobytes(),
                "dimensions": 2,
                "content_hash": content_hash(document(item)),
            }
            for item in eval_reads
        ],
    }
    records, _selected, excluded_counts = evaluate_ranking.prepare(
        eval_data, backend="test", model="test", min_history=2
    )
    assert [r[1]["id"] for r in records] == [1, 2]
    assert excluded_counts["excluded_from_recommendations"] == 1

    # 3. audit_publication_era_gate.audit: excludes flagged reads from rated_reads
    #    while still suppressing a matching candidate via ReadIdentityIndex.
    era_reads = [
        {"id": 1, "title": "Era Kept", "author": "Era A", "rating": 4, "read_at": "2024-01-01"},
        {
            "id": 2,
            "title": "Era Excluded",
            "author": "Era B",
            "rating": 5,
            "read_at": "2024-02-01",
            "exclude_from_recommendations": 1,
        },
    ]
    era_candidates = [
        {
            "id": 20,
            "title": "Era Excluded",
            "author": "Era B",
            "status": "new",
            "source_id": 7,
            "quality_status": "accepted",
        },
        {
            "id": 21,
            "title": "Era Fresh",
            "author": "Era C",
            "status": "new",
            "source_id": 7,
            "quality_status": "accepted",
        },
    ]
    era_capture = {
        "reads": era_reads,
        "candidates": era_candidates,
        "sources": [{"id": 7, "enabled": 1}],
        "settings": {"embedding_backend": "test", "embedding_model": "test"},
        "embeddings": [
            {
                "entity_type": kind,
                "entity_id": item["id"],
                "backend": "test",
                "model": "test",
                "vector": base64.b64encode(vec.tobytes()).decode(),
                "dimensions": 2,
                "content_hash": content_hash(document(item)),
            }
            for kind, items in (("read", era_reads[:1]), ("candidate", era_candidates[1:]))
            for item in items
        ],
    }
    era_result = era_gate.audit(era_capture, {})
    assert era_result["rated_reads"] == 1
    assert era_result["eligible_candidates"] == 1

