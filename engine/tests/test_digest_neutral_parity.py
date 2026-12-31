"""Digest saved neutral views match Discover neutral ranking."""
from __future__ import annotations

import asyncio
import json
import sqlite3

import pytest

from afterword_engine import digest, main
from afterword_engine.config import settings
from afterword_engine.database import initialize, mutate_saved_filter_presets, rows, transaction


def _insert_candidate(
    con,
    source_id: int,
    *,
    title: str,
    author: str,
    score: float,
    release_date: str | None = None,
    description: str = "",
    metadata_confidence: float = 0.9,
) -> int:
    cur = con.execute(
        "INSERT INTO candidates(source_id,title,author,normalized_key,score,release_date,description,status) "
        "VALUES(?,?,?,?,?,?,?,'recommended')",
        (
            source_id,
            title,
            author,
            f"{title.lower().replace(' ', '-')}-{author.lower().replace(' ', '-')}",
            score,
            release_date,
            description,
        ),
    )
    cid = int(cur.lastrowid)
    con.execute(
        "UPDATE candidate_quality SET quality_status='accepted', metadata_confidence=? "
        "WHERE candidate_id=?",
        (metadata_confidence, cid),
    )
    return cid


def _attach_verified_first_publication_year(
    con,
    candidate_id: int,
    *,
    work_id: str,
    year: int,
) -> None:
    con.execute(
        "UPDATE candidate_quality SET quality_status='accepted', provider='openlibrary', "
        "provider_id=?, work_id=?, openlibrary_work_id=? WHERE candidate_id=?",
        (work_id, work_id, work_id, candidate_id),
    )
    payload = {
        "field": "description",
        "field_provenance": {
            "provider": "openlibrary",
            "provider_id": work_id,
        },
        "payload": {
            "key": work_id,
            "publication_date": str(year),
            "publication_date_source_field": "first_publish_year",
        },
    }
    con.execute(
        "INSERT INTO metadata_field_provenance("
        "entity_type,entity_id,field,provider,provider_id,confidence,source_payload"
        ") VALUES('candidate',?,'description','openlibrary',?,0.95,?)",
        (candidate_id, work_id, json.dumps(payload)),
    )


def _digest_values(preset_id: str, *, maximum_books: int = 2) -> dict[str, str]:
    return {
        "digest_minimum_score": "0",
        "digest_maximum_books": str(maximum_books),
        "digest_only_new": "0",
        "digest_filter_preset_id": preset_id,
        "digest_channels": "webhook",
        "digest_webhook_format": "json",
        "digest_app_url": "https://example.invalid",
    }


def _discover_ids(*, limit: int, search: str | None = None) -> list[int]:
    result, _, _ = main.tracked_recommendations_page(
        status="recommended",
        sort="neutral",
        search=search,
        limit=limit,
        track=False,
    )
    return [int(item["id"]) for item in result]


def _preview_ids(values: dict[str, str]) -> list[int]:
    return [int(item["id"]) for item in digest.digest_preview(values)["items"]]


def _send_and_capture_ids(values: dict[str, str], monkeypatch) -> list[int]:
    sent: list[dict] = []

    async def capture(_config, payload):
        sent.append(payload)

    monkeypatch.setattr(digest, "_send_webhook", capture)
    result = asyncio.run(digest.send_digest(values))
    assert result["status"] == "sent"
    assert len(sent) == 1
    return [int(item["id"]) for item in sent[0]["body"]["books"]]


@pytest.fixture
def neutral_catalog(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "neutral-parity.db"))
    initialize(seed_demo=False)
    with transaction() as con:
        source_id = int(
            con.execute(
                "INSERT INTO sources(name, url, enabled) VALUES(?, ?, 1)",
                ("Synthetic feed", "https://example.invalid/feed"),
            ).lastrowid
        )
        older_high_score = _insert_candidate(
            con,
            source_id,
            title="Harbor Lantern",
            author="Mira Vale",
            score=98,
            release_date="2023-03-10",
        )
        newer_low_score = _insert_candidate(
            con,
            source_id,
            title="Quiet River",
            author="Tessa Rowan",
            score=52,
            release_date="2025-11-04",
        )
        middle_mid_score = _insert_candidate(
            con,
            source_id,
            title="Mountain Path",
            author="Jonas Elm",
            score=76,
            release_date="2024-07-19",
        )
    preset, _, _ = mutate_saved_filter_presets(
        "add",
        name="Neutral",
        view="discover",
        filters={"sort": "neutral"},
    )
    return {
        "source_id": source_id,
        "older_high_score": older_high_score,
        "newer_low_score": newer_low_score,
        "middle_mid_score": middle_mid_score,
        "preset_id": preset["id"],
    }


@pytest.mark.parametrize("maximum_books", [1, 2])
def test_neutral_selection_and_ordering_match_discover(
    neutral_catalog,
    monkeypatch,
    maximum_books,
):
    expected_full = [
        neutral_catalog["newer_low_score"],
        neutral_catalog["middle_mid_score"],
    ]
    expected = expected_full[:maximum_books]
    values = _digest_values(neutral_catalog["preset_id"], maximum_books=maximum_books)

    assert _discover_ids(limit=maximum_books) == expected
    assert _preview_ids(values) == expected
    assert _send_and_capture_ids(values, monkeypatch) == expected


def test_neutral_literal_query_tiering_matches_discover(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "neutral-query.db"))
    initialize(seed_demo=False)
    with transaction() as con:
        source_id = int(
            con.execute(
                "INSERT INTO sources(name, url, enabled) VALUES(?, ?, 1)",
                ("Synthetic feed", "https://example.invalid/feed"),
            ).lastrowid
        )
        desc_match_newest_high_score = _insert_candidate(
            con,
            source_id,
            title="Evening Glass",
            author="Nora Bell",
            score=99,
            release_date="2026-02-01",
            description="A story about an old compass lost at sea.",
        )
        author_match_mid = _insert_candidate(
            con,
            source_id,
            title="Tidewater Notes",
            author="Clara Compass",
            score=80,
            release_date="2025-05-01",
        )
        title_match_oldest_low_score = _insert_candidate(
            con,
            source_id,
            title="The Compass",
            author="Owen Reed",
            score=35,
            release_date="2020-01-15",
        )
    preset, _, _ = mutate_saved_filter_presets(
        "add",
        name="Neutral Compass",
        view="discover",
        filters={"sort": "neutral", "q": "compass"},
    )
    expected = [
        title_match_oldest_low_score,
        author_match_mid,
        desc_match_newest_high_score,
    ]
    values = _digest_values(preset["id"], maximum_books=3)

    assert _discover_ids(limit=3, search="compass") == expected
    assert _preview_ids(values) == expected
    assert _send_and_capture_ids(values, monkeypatch) == expected


def test_neutral_first_publication_year_fallback_matches_discover(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "neutral-pub-year.db"))
    initialize(seed_demo=False)
    with transaction() as con:
        source_id = int(
            con.execute(
                "INSERT INTO sources(name, url, enabled) VALUES(?, ?, 1)",
                ("Synthetic feed", "https://example.invalid/feed"),
            ).lastrowid
        )
        undated_high_score = _insert_candidate(
            con,
            source_id,
            title="Amber Archive",
            author="Mira Vale",
            score=97,
            release_date=None,
        )
        pub_year_low_score = _insert_candidate(
            con,
            source_id,
            title="Cedar Almanac",
            author="Jonas Elm",
            score=41,
            release_date=None,
        )
        _attach_verified_first_publication_year(
            con,
            pub_year_low_score,
            work_id="/works/OL999991W",
            year=2024,
        )
    preset, _, _ = mutate_saved_filter_presets(
        "add",
        name="Neutral Undated",
        view="discover",
        filters={"sort": "neutral"},
    )
    expected = [pub_year_low_score, undated_high_score]
    values = _digest_values(preset["id"], maximum_books=2)

    assert _discover_ids(limit=2) == expected
    assert _preview_ids(values) == expected
    assert _send_and_capture_ids(values, monkeypatch) == expected


def test_neutral_falls_back_when_publication_years_table_unavailable(
    neutral_catalog,
    monkeypatch,
):
    def unavailable(*_args, **_kwargs):
        raise sqlite3.OperationalError("no such table: metadata_field_provenance")

    monkeypatch.setattr(digest, "attach_publication_years", unavailable)
    values = _digest_values(neutral_catalog["preset_id"], maximum_books=2)
    assert _preview_ids(values) == [
        neutral_catalog["newer_low_score"],
        neutral_catalog["middle_mid_score"],
    ]


def test_neutral_metadata_confidence_tie_breaker_matches_discover(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "neutral-confidence.db"))
    initialize(seed_demo=False)
    with transaction() as con:
        source_id = int(
            con.execute(
                "INSERT INTO sources(name, url, enabled) VALUES(?, ?, 1)",
                ("Synthetic feed", "https://example.invalid/feed"),
            ).lastrowid
        )
        low_conf_high_score = _insert_candidate(
            con,
            source_id,
            title="Alpha Folio",
            author="Mira Vale",
            score=99,
            release_date="2025-06-15",
            metadata_confidence=0.25,
        )
        high_conf_low_score = _insert_candidate(
            con,
            source_id,
            title="Zebra Folio",
            author="Jonas Elm",
            score=30,
            release_date="2025-06-15",
            metadata_confidence=0.95,
        )
    preset, _, _ = mutate_saved_filter_presets(
        "add",
        name="Neutral Confidence",
        view="discover",
        filters={"sort": "neutral"},
    )
    expected = [high_conf_low_score, low_conf_high_score]
    values = _digest_values(preset["id"], maximum_books=2)

    assert _discover_ids(limit=2) == expected
    assert _preview_ids(values) == expected
    assert _send_and_capture_ids(values, monkeypatch) == expected


def test_neutral_retry_preserves_original_picks(neutral_catalog, monkeypatch):
    values = _digest_values(neutral_catalog["preset_id"], maximum_books=2)
    expected = [
        neutral_catalog["newer_low_score"],
        neutral_catalog["middle_mid_score"],
    ]

    async def fail_once(_config, _payload):
        raise RuntimeError("transient webhook failure")

    monkeypatch.setattr(digest, "_send_webhook", fail_once)
    failed = asyncio.run(digest.send_digest(values))
    assert failed["status"] == "failed"

    deliveries = rows(
        "SELECT id, status, candidate_ids FROM notification_deliveries ORDER BY rowid DESC"
    )
    assert len(deliveries) == 1
    assert deliveries[0]["status"] == "failed"
    assert json.loads(deliveries[0]["candidate_ids"]) == expected

    # Retrying with different digest settings (e.g. unbound preset / smaller limit)
    # must preserve the original neutral picks and order.
    retried_payloads: list[dict] = []

    async def capture_retry(_config, payload):
        retried_payloads.append(payload)

    monkeypatch.setattr(digest, "_send_webhook", capture_retry)
    retry_values = _digest_values("", maximum_books=1)
    retry_result = asyncio.run(
        digest.retry_delivery(str(deliveries[0]["id"]), retry_values)
    )
    assert retry_result["status"] == "sent"
    assert len(retried_payloads) == 1
    assert [int(item["id"]) for item in retried_payloads[0]["body"]["books"]] == expected


def test_other_digest_sorts_unchanged(neutral_catalog):
    # Default score digest returns highest-score candidates first.
    default_values = _digest_values("", maximum_books=2)
    assert _preview_ids(default_values) == [
        neutral_catalog["older_high_score"],
        neutral_catalog["middle_mid_score"],
    ]

    # release_asc digest returns oldest release dates first.
    release_preset, _, _ = mutate_saved_filter_presets(
        "add",
        name="Release Asc",
        view="discover",
        filters={"sort": "release_asc"},
    )
    release_values = _digest_values(release_preset["id"], maximum_books=2)
    assert _preview_ids(release_values) == [
        neutral_catalog["older_high_score"],
        neutral_catalog["middle_mid_score"],
    ]
