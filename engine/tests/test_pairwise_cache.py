from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sqlite3
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from afterword_engine import pairwise_cache
from afterword_engine.database import LLM_PAIRWISE_CACHE_MIGRATION_VERSION, MIGRATIONS


def _cache_database(tmp_path: Path, *, restore_epoch: int = 3) -> Path:
    path = tmp_path / "pairwise-cache.sqlite3"
    with sqlite3.connect(path) as con:
        con.execute("CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT NOT NULL, secret INTEGER NOT NULL DEFAULT 0)")
        con.execute(
            "INSERT INTO settings(key,value) VALUES('restore_epoch',?)",
            (str(restore_epoch),),
        )
        script = dict(MIGRATIONS)[LLM_PAIRWISE_CACHE_MIGRATION_VERSION]
        con.executescript(script)
    return path


def _key(index: int) -> str:
    return hashlib.sha256(f"key-{index}".encode()).hexdigest()


def _payload(first_id: int = 11, second_id: int = 12) -> dict[str, object]:
    return {
        "version": 1,
        "pairs": [
            {
                "first_id": first_id,
                "second_id": second_id,
                "position": 7,
                "winner_id": second_id,
            }
        ],
    }


def test_store_persists_only_validated_outcomes_and_expires(tmp_path: Path) -> None:
    path = _cache_database(tmp_path)
    payload = _payload()

    assert pairwise_cache.store(path, _key(1), payload, restore_epoch=3, expected_generation=0, now=100.0)
    assert pairwise_cache.load(path, _key(1), restore_epoch=3, now=101.0) == payload
    assert pairwise_cache.load(path, _key(1), restore_epoch=2, now=101.0) is None
    assert pairwise_cache.load(
        path,
        _key(1),
        restore_epoch=3,
        now=100.0 + pairwise_cache.PAIRWISE_CACHE_TTL_SECONDS,
    ) is None

    with sqlite3.connect(path) as con:
        raw = con.execute(
            "SELECT payload_json FROM llm_pairwise_cache WHERE cache_key=?", (_key(1),)
        ).fetchone()[0]
    assert json.loads(raw) == payload
    assert "title" not in raw and "reason" not in raw and "secret" not in raw

    with sqlite3.connect(path) as con:
        con.execute("UPDATE settings SET value='4' WHERE key='restore_epoch'")
    assert pairwise_cache.load(path, _key(1), restore_epoch=3, now=101.0) is None


def test_cache_is_bounded_to_recent_entries(tmp_path: Path) -> None:
    path = _cache_database(tmp_path)
    for index in range(pairwise_cache.MAX_PAIRWISE_CACHE_ENTRIES + 8):
        assert pairwise_cache.store(
            path, _key(index), _payload(index * 2 + 1, index * 2 + 2),
            restore_epoch=3, expected_generation=0, now=1000.0 + index,
        )

    with sqlite3.connect(path) as con:
        rows = con.execute(
            "SELECT cache_key FROM llm_pairwise_cache ORDER BY created_at"
        ).fetchall()
    assert len(rows) == pairwise_cache.MAX_PAIRWISE_CACHE_ENTRIES
    assert _key(0) not in {row[0] for row in rows}
    assert _key(pairwise_cache.MAX_PAIRWISE_CACHE_ENTRIES + 7) in {
        row[0] for row in rows
    }


def test_missing_legacy_and_corrupt_databases_fail_open(tmp_path: Path) -> None:
    missing = tmp_path / "not-created.sqlite3"
    assert pairwise_cache.load(missing, _key(1), restore_epoch=0) is None
    assert not pairwise_cache.store(missing, _key(1), _payload(), restore_epoch=0)
    assert not missing.exists()

    legacy = tmp_path / "legacy.sqlite3"
    with sqlite3.connect(legacy) as con:
        con.execute("CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        con.execute("CREATE TABLE llm_pairwise_cache(old_payload TEXT)")
    assert pairwise_cache.load(legacy, _key(1), restore_epoch=0) is None
    assert not pairwise_cache.store(legacy, _key(1), _payload(), restore_epoch=0)

    corrupt = tmp_path / "corrupt.sqlite3"
    with sqlite3.connect(corrupt) as con:
        con.execute("CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        con.execute("INSERT INTO settings(key,value) VALUES('restore_epoch','3')")
        con.execute(
            """CREATE TABLE llm_pairwise_cache (
                cache_key TEXT PRIMARY KEY,
                restore_epoch INTEGER NOT NULL,
                created_at REAL NOT NULL,
                expires_at REAL NOT NULL,
                payload_json TEXT NOT NULL
            )"""
        )
        con.execute(
            "INSERT INTO llm_pairwise_cache VALUES(?,?,?,?,?)",
            (_key(1), 3, 1.0, 9999999999.0, "not-json"),
        )
    assert pairwise_cache.load(corrupt, _key(1), restore_epoch=3, now=2.0) is None


def test_clear_removes_profile_rows(tmp_path: Path) -> None:
    path = _cache_database(tmp_path)
    assert pairwise_cache.store(path, _key(1), _payload(), restore_epoch=3, expected_generation=0)

    assert pairwise_cache.clear(path)
    assert pairwise_cache.load(path, _key(1), restore_epoch=3) is None
    with sqlite3.connect(path) as con:
        assert con.execute("SELECT count(*) FROM llm_pairwise_cache").fetchone()[0] == 0


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE settings SET value='4' WHERE key='restore_epoch'",
        "DELETE FROM settings WHERE key='restore_epoch'",
        "DELETE FROM settings",
        "INSERT INTO settings(key,value) VALUES('llm_rerank_enabled','0')",
    ],
)
def test_old_binary_reset_and_erasure_clear_cache_and_fence_late_writes(
    tmp_path: Path, statement: str
) -> None:
    path = _cache_database(tmp_path)
    generation = pairwise_cache.capture_generation(path)
    assert generation == 0
    assert pairwise_cache.store(path, _key(1), _payload(), restore_epoch=3, expected_generation=generation)
    with sqlite3.connect(path) as con:
        con.execute(statement)
        assert con.execute("SELECT count(*) FROM llm_pairwise_cache").fetchone()[0] == 0
    assert pairwise_cache.capture_generation(path) == generation + 1
    assert not pairwise_cache.store(path, _key(1), _payload(), restore_epoch=3, expected_generation=generation)


def test_settings_invalidation_is_transactional_and_ignores_status_updates(tmp_path: Path) -> None:
    path = _cache_database(tmp_path)
    with sqlite3.connect(path) as con:
        con.execute("INSERT INTO settings(key,value) VALUES('llm_rerank_model','local-model')")
    generation = pairwise_cache.capture_generation(path)
    assert pairwise_cache.store(path, _key(1), _payload(), restore_epoch=3, expected_generation=generation)
    with sqlite3.connect(path) as con:
        con.execute("INSERT INTO settings(key,value) VALUES('llm_rerank_last_status','ok')")
        con.execute("UPDATE settings SET value='local-model' WHERE key='llm_rerank_model'")
        assert con.execute("SELECT count(*) FROM llm_pairwise_cache").fetchone()[0] == 1
        con.execute("UPDATE settings SET value='another-model' WHERE key='llm_rerank_model'")
        assert con.execute("SELECT count(*) FROM llm_pairwise_cache").fetchone()[0] == 0
        con.rollback()
    assert pairwise_cache.capture_generation(path) == generation
    assert pairwise_cache.load(path, _key(1), restore_epoch=3) == _payload()
    with sqlite3.connect(path) as con:
        con.execute("UPDATE settings SET value='another-model' WHERE key='llm_rerank_model'")
    assert pairwise_cache.capture_generation(path) == generation + 1
    assert not pairwise_cache.store(path, _key(1), _payload(), restore_epoch=3, expected_generation=generation)


def test_reapplying_migration_preserves_generation_and_cache(tmp_path: Path) -> None:
    path = _cache_database(tmp_path)
    with sqlite3.connect(path) as con:
        con.execute("INSERT INTO settings(key,value) VALUES('llm_rerank_model','local-model')")
    generation = pairwise_cache.capture_generation(path)
    assert pairwise_cache.store(path, _key(1), _payload(), restore_epoch=3, expected_generation=generation)
    with sqlite3.connect(path) as con:
        con.executescript(dict(MIGRATIONS)[LLM_PAIRWISE_CACHE_MIGRATION_VERSION])
    assert pairwise_cache.capture_generation(path) == generation
    assert pairwise_cache.load(path, _key(1), restore_epoch=3) == _payload()


def test_disabling_waits_for_writer_and_clears_in_the_settings_transaction(tmp_path: Path) -> None:
    path = _cache_database(tmp_path)
    generation = pairwise_cache.capture_generation(path)
    assert pairwise_cache.store(path, _key(1), _payload(), restore_epoch=3, expected_generation=generation)
    with sqlite3.connect(path) as holder, sqlite3.connect(path, timeout=0.01) as updater:
        holder.execute("BEGIN IMMEDIATE")
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            updater.execute("INSERT INTO settings(key,value) VALUES('llm_rerank_enabled','0')")
        holder.rollback()
        updater.execute("INSERT INTO settings(key,value) VALUES('llm_rerank_enabled','0')")
        assert updater.execute("SELECT count(*) FROM llm_pairwise_cache").fetchone()[0] == 0
    assert not pairwise_cache.store(path, _key(1), _payload(), restore_epoch=3, expected_generation=generation)


def test_saving_disabled_setting_again_clears_any_residual_cache(tmp_path: Path) -> None:
    path = _cache_database(tmp_path)
    with sqlite3.connect(path) as con:
        con.execute("INSERT INTO settings(key,value) VALUES('llm_rerank_enabled','0')")
    generation = pairwise_cache.capture_generation(path)
    assert pairwise_cache.store(path, _key(1), _payload(), restore_epoch=3, expected_generation=generation)
    with sqlite3.connect(path) as con:
        con.execute("UPDATE settings SET value='0' WHERE key='llm_rerank_enabled'")
        assert con.execute("SELECT count(*) FROM llm_pairwise_cache").fetchone()[0] == 0
    assert pairwise_cache.capture_generation(path) == generation + 1


def test_cache_round_trip_preserves_randomized_forward_orientation() -> None:
    pair = {
        "first_id": 11,
        "second_id": 12,
        "first_position": 7,
        "forward_comparison_id": "8a70d390c1",
        "reverse_comparison_id": "07ddac397c",
        "forward_first_is_a": False,
    }
    decisions = [
        {"comparison_id": "8a70d390c1", "choice": "A"},
        {"comparison_id": "07ddac397c", "choice": "B"},
    ]

    outcome = pairwise_cache.normalize_decisions([pair], decisions)
    restored = pairwise_cache.decisions_for_pairs([pair], outcome)

    assert outcome["pairs"] == [
        {"first_id": 11, "second_id": 12, "position": 7, "winner_id": 12}
    ]
    assert restored == [
        {"comparison_id": "8a70d390c1", "choice": "A", "reason": ""},
        {"comparison_id": "07ddac397c", "choice": "B", "reason": ""},
    ]
