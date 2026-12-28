"""Digest saved contrast views use the same eligible evidence as Discover."""
from __future__ import annotations

import asyncio
import sqlite3

import numpy as np
import pytest

from afterword_engine import digest, main
from afterword_engine.config import settings
from afterword_engine.database import initialize, mutate_saved_filter_presets, transaction
from afterword_engine.embeddings import content_hash
from afterword_engine.scoring import document


@pytest.fixture
def contrast_catalog(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "contrast-parity.db"))
    initialize(seed_demo=False)
    candidates = []
    with transaction() as con:
        source = con.execute(
            "INSERT INTO sources(name, url, enabled) VALUES(?, ?, 1)",
            ("Synthetic feed", "https://example.invalid/feed"),
        ).lastrowid
        con.executemany(
            "INSERT INTO settings(key,value) VALUES(?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            [("embedding_backend", "local"), ("embedding_model", "hashing-768")],
        )
        for title, author, score in (
            ("Harbor Lantern", "Mira Vale", 95),
            ("Mountain Path", "Jonas Elm", 94),
            ("Quiet River", "Tessa Rowan", 93),
        ):
            cur = con.execute(
                "INSERT INTO candidates(source_id,title,author,normalized_key,score,status) "
                "VALUES(?,?,?,?,?,'recommended')",
                (source, title, author, title.lower().replace(" ", "-"), score),
            )
            cid = int(cur.lastrowid)
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted', metadata_confidence=0.9 "
                "WHERE candidate_id=?", (cid,),
            )
            candidates.append(cid)
    preset, _, _ = mutate_saved_filter_presets(
        "add", name="Contrast", view="discover", filters={"sort": "contrast"},
    )
    return candidates, {
        "digest_minimum_score": "0", "digest_maximum_books": "2",
        "digest_only_new": "0", "digest_filter_preset_id": preset["id"],
        "digest_channels": "webhook", "digest_webhook_format": "json",
        "digest_app_url": "https://example.invalid",
    }


def _discover_ids():
    result, _, _ = main.tracked_recommendations_page(
        status="recommended", sort="contrast", limit=2, track=False,
    )
    return [item["id"] for item in result]


def _preview_ids(values):
    return [item["id"] for item in digest.digest_preview(values)["items"]]


def _store_vectors(candidate_ids, vectors):
    with transaction() as con:
        for cid, vector in zip(candidate_ids, vectors, strict=True):
            item = dict(con.execute("SELECT * FROM candidates WHERE id=?", (cid,)).fetchone())
            values = np.asarray(vector, dtype=np.float32)
            con.execute(
                "INSERT INTO embeddings(entity_type,entity_id,backend,model,vector,dimensions,content_hash) "
                "VALUES('candidate',?,'local','hashing-768',?,?,?)",
                (cid, values.tobytes(), len(values), content_hash(document(item))),
            )


def test_contrast_preview_and_send_respect_metadata_confidence(contrast_catalog, monkeypatch):
    ids, values = contrast_catalog
    with transaction() as con:
        con.execute("UPDATE candidate_quality SET metadata_confidence=0.1 WHERE candidate_id=?", (ids[0],))
    expected = ids[1:]
    assert _discover_ids() == expected
    assert _preview_ids(values) == expected

    sent = []

    async def capture(_config, payload):
        sent.append(payload)

    monkeypatch.setattr(digest, "_send_webhook", capture)
    assert asyncio.run(digest.send_digest(values))["status"] == "sent"
    assert [item["id"] for item in sent[0]["body"]["books"]] == expected


def test_contrast_uses_cached_vectors_like_discover(contrast_catalog, monkeypatch):
    ids, values = contrast_catalog
    _store_vectors(ids, ([1, 0], [1, 0], [0, 1]))
    assert _discover_ids() == [ids[0], ids[2]]
    assert _preview_ids(values) == [ids[0], ids[2]]
    sent = []

    async def capture(_config, payload):
        sent.append(payload)

    monkeypatch.setattr(digest, "_send_webhook", capture)
    assert asyncio.run(digest.send_digest(values))["status"] == "sent"
    assert [item["id"] for item in sent[0]["body"]["books"]] == [ids[0], ids[2]]


def test_contrast_ignores_the_previous_synopsis_until_its_vector_is_current(contrast_catalog):
    ids, values = contrast_catalog
    _store_vectors(ids, ([1, 0], [1, 0], [0, 1]))
    with transaction() as con:
        con.execute("UPDATE candidates SET description='Corrected synopsis' WHERE id=?", (ids[0],))
    assert _discover_ids() == _preview_ids(values) == ids[:2]

    with transaction() as con:
        con.execute("DELETE FROM embeddings WHERE entity_type='candidate' AND entity_id=?", (ids[0],))
    _store_vectors(ids[:1], ([1, 0],))
    assert _discover_ids() == _preview_ids(values) == [ids[0], ids[2]]


@pytest.mark.parametrize("cache", ["absent", "incompatible"])
def test_contrast_without_compatible_vectors_falls_back(contrast_catalog, cache):
    ids, values = contrast_catalog
    if cache == "incompatible":
        # Mixed dimensions make the shared cache loader reject the whole map.
        _store_vectors(ids, ([1, 0], [1, 0, 0], [0, 1]))
    assert _discover_ids() == ids[:2]
    assert _preview_ids(values) == ids[:2]


def test_contrast_falls_back_if_cache_table_is_unavailable(contrast_catalog, monkeypatch):
    ids, values = contrast_catalog

    def unavailable(*_args, **_kwargs):
        raise sqlite3.OperationalError("no such table: embeddings")

    monkeypatch.setattr(digest, "load_cached_candidate_vectors", unavailable)
    assert _preview_ids(values) == ids[:2]


def test_other_digest_sorts_do_not_load_vectors(contrast_catalog, monkeypatch):
    ids, values = contrast_catalog

    def unexpected(*_args, **_kwargs):
        pytest.fail("cache should only be loaded for a contrast view")

    monkeypatch.setattr(digest, "load_cached_candidate_vectors", unexpected)
    assert _preview_ids({**values, "digest_filter_preset_id": ""}) == ids[:2]
    preset, _, _ = mutate_saved_filter_presets(
        "add", name="Release", view="discover", filters={"sort": "release_asc"},
    )
    assert _preview_ids({**values, "digest_filter_preset_id": preset["id"]}) == ids[:2]
