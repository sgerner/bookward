from __future__ import annotations

from datetime import date, timedelta
import json

from fastapi.testclient import TestClient

from afterword_engine.database import connect, follow_author, initialize, mute_author
from afterword_engine.main import app
from auth_helpers import authenticated_headers


def _insert_source(con, name: str = "Feed A") -> int:
    cur = con.execute(
        "INSERT INTO sources(name, url, enabled) VALUES (?, ?, 1)",
        (name, f"https://example.com/{name.lower().replace(' ', '-')}.xml"),
    )
    return int(cur.lastrowid)


def _insert_candidate(
    con,
    *,
    source_id: int,
    title: str,
    author: str,
    status: str = "recommended",
    genres: list[str] | None = None,
    release_date: str | None = "2024-05-01",
    date_kind: str = "publication",
    score: float = 82.0,
) -> int:
    normalized_key = f"{title.lower()}::{author.lower()}"
    cur = con.execute(
        "INSERT INTO candidates("
        "source_id, title, author, description, genres, explanation, "
        "release_date, date_kind, score, status, normalized_key"
        ") VALUES (?, ?, ?, '', ?, '[]', ?, ?, ?, ?, ?)",
        (
            source_id,
            title,
            author,
            json.dumps(genres or ["Science Fiction"]),
            release_date,
            date_kind,
            score,
            status,
            normalized_key,
        ),
    )
    candidate_id = int(cur.lastrowid)
    con.execute(
        "INSERT OR REPLACE INTO candidate_quality(candidate_id, quality_status, flags_json) "
        "VALUES (?, 'accepted', '[]')",
        (candidate_id,),
    )
    return candidate_id


def test_author_summary_rejects_missing_or_invalid_query():
    initialize(seed_demo=False)
    with TestClient(app) as client:
        headers = authenticated_headers()
        res_empty = client.get("/api/authors/summary", headers=headers)
        assert res_empty.status_code == 400

        res_blank = client.get(
            "/api/authors/summary", params={"author": "   "}, headers=headers
        )
        assert res_blank.status_code == 400

        res_punct = client.get(
            "/api/authors/summary", params={"author": "???"}, headers=headers
        )
        assert res_punct.status_code == 400


def test_author_summary_aggregates_all_buckets_and_sorts_upcoming():
    initialize(seed_demo=False)
    future_early = (date.today() + timedelta(days=45)).isoformat()
    future_late = (date.today() + timedelta(days=120)).isoformat()

    with connect() as con:
        con.execute("DELETE FROM reads")
        source_id = _insert_source(con)
        con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source, exclude_from_recommendations) "
            "VALUES (?, ?, ?, ?, 'manual', 0)",
            ("Gideon the Ninth (The Locked Tomb, #1)", "Tamsyn Muir", 5.0, "2024-01-10"),
        )
        con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source, exclude_from_recommendations) "
            "VALUES (?, ?, ?, ?, 'manual', 0)",
            ("Harrow the Ninth (The Locked Tomb, #2)", "Tamsyn Muir", 4.0, "2024-03-15"),
        )
        _insert_candidate(
            con,
            source_id=source_id,
            title="Nona the Ninth (The Locked Tomb, #3)",
            author="Tamsyn Muir",
            status="saved",
            release_date="2022-09-13",
            score=91.0,
        )
        _insert_candidate(
            con,
            source_id=source_id,
            title="Alecto the Ninth (The Locked Tomb, #4)",
            author="Tamsyn Muir",
            status="saved",
            release_date=future_late,
            score=88.0,
        )
        _insert_candidate(
            con,
            source_id=source_id,
            title="Princess Floralinda and the Forty-Flight Tower",
            author="Tamsyn Muir",
            status="recommended",
            release_date="2020-10-31",
            score=90.0,
        )
        _insert_candidate(
            con,
            source_id=source_id,
            title="Upcoming Novella by Muir",
            author="Tamsyn Muir",
            status="recommended",
            release_date=future_early,
            score=78.0,
        )
        _insert_candidate(
            con,
            source_id=source_id,
            title="Deferred Muir Title",
            author="Tamsyn Muir",
            status="maybe_later",
            release_date="2021-06-01",
            score=70.0,
        )
        rejected_id = _insert_candidate(
            con,
            source_id=source_id,
            title="Passed Muir Title",
            author="Tamsyn Muir",
            status="rejected",
            release_date="2019-06-01",
            score=60.0,
        )
        con.execute(
            "INSERT INTO feedback(candidate_id, action) VALUES (?, 'reject')",
            (rejected_id,),
        )
        dnf_id = _insert_candidate(
            con,
            source_id=source_id,
            title="DNF Muir Title",
            author="Tamsyn Muir",
            status="dnf",
            release_date="2018-06-01",
            score=55.0,
        )
        con.execute(
            "INSERT INTO feedback(candidate_id, action) VALUES (?, 'dnf')",
            (dnf_id,),
        )
        _insert_candidate(
            con,
            source_id=source_id,
            title="Unrelated Author Book",
            author="Octavia E. Butler",
            status="recommended",
            release_date="1993-10-01",
            score=95.0,
        )
        follow_author("Tamsyn Muir", connection=con)

    with TestClient(app) as client:
        res = client.get(
            "/api/authors/summary",
            params={"author": "Tamsyn Muir"},
            headers=authenticated_headers(),
        )
        assert res.status_code == 200
        body = res.json()

    assert body["canonical_key"] == "tamsyn muir"
    assert body["display_name"] == "Tamsyn Muir"
    assert body["followed"] is True
    assert body["muted"] is False
    assert body["read_count"] == 2
    assert body["average_rating"] == 4.5
    assert body["upcoming_count"] == 2
    assert body["counts"] == {
        "read": 2,
        "shortlist": 2,
        "discover": 2,
        "past_decisions": 3,
    }
    # Upcoming releases sort first in Shortlist and Discover
    assert body["shortlist"][0]["title"] == "Alecto the Ninth (The Locked Tomb, #4)"
    assert body["shortlist"][0]["release_status"] == "upcoming"
    assert body["shortlist"][0]["series_continuation"] is True
    assert body["shortlist"][1]["title"] == "Nona the Ninth (The Locked Tomb, #3)"
    assert body["shortlist"][1]["release_status"] == "published"

    assert body["discover"][0]["title"] == "Upcoming Novella by Muir"
    assert body["discover"][0]["release_status"] == "upcoming"
    assert body["discover"][1]["title"] == "Princess Floralinda and the Forty-Flight Tower"
    assert body["discover"][1]["release_status"] == "published"

    past_statuses = {item["title"]: item["status"] for item in body["past_decisions"]}
    assert past_statuses == {
        "Deferred Muir Title": "maybe_later",
        "Passed Muir Title": "rejected",
        "DNF Muir Title": "dnf",
    }

    # Candidate IDs are unique across all candidate buckets
    all_candidate_ids = [
        item["id"]
        for bucket in ("shortlist", "discover", "past_decisions")
        for item in body[bucket]
    ]
    assert len(all_candidate_ids) == len(set(all_candidate_ids))


def test_author_summary_canonical_diacritics_initials_and_coauthors():
    initialize(seed_demo=False)
    with connect() as con:
        con.execute("DELETE FROM reads")
        source_id = _insert_source(con)
        # Diacritic variant in reads
        con.execute(
            "INSERT INTO reads(title, author, additional_authors, rating, read_at, source) "
            "VALUES (?, ?, ?, ?, ?, 'manual')",
            ("Sostiene Pereira", "José Saramago", "R. F. Kuang", 5.0, "2024-02-01"),
        )
        # Co-authored candidate with initials variant
        _insert_candidate(
            con,
            source_id=source_id,
            title="Co-Authored Anthology",
            author="R.F. Kuang & Silvia Moreno-Garcia",
            status="recommended",
            release_date="2023-05-01",
            score=87.0,
        )
        # Diacritic variant in candidates
        _insert_candidate(
            con,
            source_id=source_id,
            title="Blindness",
            author="Jose Saramago",
            status="saved",
            release_date="1995-01-01",
            score=92.0,
        )

    with TestClient(app) as client:
        headers = authenticated_headers()
        res_kuang = client.get(
            "/api/authors/summary",
            params={"author": "R. F. Kuang"},
            headers=headers,
        )
        assert res_kuang.status_code == 200
        kuang_body = res_kuang.json()
        assert kuang_body["canonical_key"] == "rf kuang"
        assert [r["title"] for r in kuang_body["read"]] == ["Sostiene Pereira"]
        assert [d["title"] for d in kuang_body["discover"]] == ["Co-Authored Anthology"]

        res_saramago = client.get(
            "/api/authors/summary",
            params={"key": "jose saramago"},
            headers=headers,
        )
        assert res_saramago.status_code == 200
        saramago_body = res_saramago.json()
        assert saramago_body["canonical_key"] == "jose saramago"
        assert len(saramago_body["read"]) == 1
        assert len(saramago_body["shortlist"]) == 1


def test_author_summary_excluded_reads_and_muted_status():
    initialize(seed_demo=False)
    with connect() as con:
        con.execute("DELETE FROM reads")
        source_id = _insert_source(con)
        con.execute(
            "INSERT INTO reads(title, author, rating, read_at, source, exclude_from_recommendations) "
            "VALUES (?, ?, ?, ?, 'manual', 1)",
            ("Excluded Book (Excluded Saga, #1)", "Alex Author", 2.0, "2024-01-01"),
        )
        _insert_candidate(
            con,
            source_id=source_id,
            title="Excluded Saga Book 2 (Excluded Saga, #2)",
            author="Alex Author",
            status="saved",
            release_date="2024-06-01",
            score=75.0,
        )
        mute_author("Alex Author", connection=con)

    with TestClient(app) as client:
        res = client.get(
            "/api/authors/summary",
            params={"author": "Alex Author"},
            headers=authenticated_headers(),
        )
        assert res.status_code == 200
        body = res.json()

    assert body["muted"] is True
    assert body["followed"] is False
    assert body["read_count"] == 1
    assert body["read"][0]["exclude_from_recommendations"] is True
    # Excluded reads do not trigger started-series continuation badges
    assert body["shortlist"][0]["series_continuation"] is False


def test_author_summary_empty_results():
    initialize(seed_demo=False)
    with connect() as con:
        con.execute("DELETE FROM reads")

    with TestClient(app) as client:
        res = client.get(
            "/api/authors/summary",
            params={"author": "Nonexistent Writer"},
            headers=authenticated_headers(),
        )
        assert res.status_code == 200
        body = res.json()

    assert body["canonical_key"] == "nonexistent writer"
    assert body["display_name"] == "Nonexistent Writer"
    assert body["followed"] is False
    assert body["muted"] is False
    assert body["read_count"] == 0
    assert body["average_rating"] is None
    assert body["upcoming_count"] == 0
    assert body["read"] == []
    assert body["shortlist"] == []
    assert body["discover"] == []
    assert body["past_decisions"] == []
