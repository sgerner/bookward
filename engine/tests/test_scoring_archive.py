import asyncio
import json
import lzma
import threading
import time
from pathlib import Path

import pytest

from afterword_engine import backups, decision_evidence, scoring_archive
from afterword_engine.config import settings
from afterword_engine.database import connect, database_lock, initialize, transaction
from afterword_engine.decision_evidence import (
    purge_recommendation_evidence,
    rotate_recommendation_evidence_if_needed,
)
from afterword_engine.maintenance import run_storage_maintenance
from afterword_engine.scoring import score_all
from afterword_engine.scoring_evidence import load_scoring_batch

from test_scoring_evidence import _CachedEmbedder, _candidate, _create_production_shape

LINK_TABLES = (
    "scoring_batch_candidates",
    "scoring_batch_reads",
    "scoring_batch_vectors",
    "scoring_batch_shelf_matches",
)


@pytest.fixture()
def database(tmp_path: Path, monkeypatch):
    settings.db = str(tmp_path / "scoring-archive.db")
    initialize()
    monkeypatch.setattr(scoring_archive, "SCORING_ARCHIVE_GROUP_SIZE", 3)
    monkeypatch.setattr(scoring_archive, "SCORING_ARCHIVE_KEEP_NEWEST", 2)
    monkeypatch.setattr(scoring_archive, "SCORING_ARCHIVE_DELETE_PAUSE_SECONDS", 0)
    return settings.db


def _passes(count, start=0):
    """Score repeatedly, changing an input each time so every pass is recorded."""

    for index in range(start, start + count):
        with transaction() as con:
            con.execute(
                "UPDATE candidates SET description=?, score_batch_id=score_batch_id "
                "WHERE title='A New Book'",
                (f"A grounded description for A New Book. Edition {index}.",),
            )
            con.execute("DELETE FROM embeddings WHERE entity_type='candidate'")
        asyncio.run(score_all(embedder=_Embedder()))


class _Embedder(_CachedEmbedder):
    async def embed(self, texts):
        return [[0.7, 0.4, 0.2] for _ in texts]


def _batch_ids():
    with connect() as con:
        return [row[0] for row in con.execute("SELECT id FROM scoring_batches ORDER BY captured_at")]


def _stored(table):
    with connect() as con:
        return con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def _snapshot(batch_ids):
    with connect() as con:
        return {batch_id: load_scoring_batch(con, batch_id) for batch_id in batch_ids}


def _rows(batch_id):
    with connect() as con:
        return {
            table: sorted(
                tuple(row)
                for row in con.execute(f"SELECT * FROM {table} WHERE batch_id=?", (batch_id,))
            )
            for table in LINK_TABLES
        }


def _everything_archived_as_text():
    """All that the archive tables still hold, with every archive expanded."""

    parts = []
    with connect() as con:
        for row in con.execute("SELECT compressed FROM scoring_batch_archives"):
            parts.append(lzma.decompress(row[0]).decode("utf-8", "replace"))
    return "".join(parts)


def _used_bytes():
    with connect() as con:
        return con.execute("SELECT used_bytes FROM recommendation_evidence_budget").fetchone()[0]


def _shelve(title, author):
    with transaction() as con:
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf,source,title,author) "
            "VALUES('to-read','goodreads_rss',?,?)",
            (title, author),
        )


def test_archived_batches_load_and_restore_identically(database):
    _create_production_shape(database)
    _shelve("A New Book", "N. Writer")
    _passes(5)
    ids = _batch_ids()
    assert len(ids) == 5
    before = _snapshot(ids)
    rows = {batch_id: _rows(batch_id) for batch_id in ids}
    assert rows[ids[0]]["scoring_batch_shelf_matches"]
    used = _used_bytes()

    assert scoring_archive.pack_next_group() == 3
    # The newest two stay live, and a partial group waits.
    assert scoring_archive.pack_next_group() == 0
    assert _batch_ids() == ids[3:]
    assert _snapshot(ids) == before
    assert _used_bytes() < used

    # Shared vectors survive every pruning path while only the archive uses them.
    with transaction() as con:
        decision_evidence._prune_unreferenced_evidence_vectors(con)
    assert _snapshot(ids) == before

    with transaction() as con:
        assert scoring_archive.remove_archived_batches(con, [ids[1]]) == {ids[1]}
    assert sorted(_batch_ids()) == sorted([ids[0], ids[2], *ids[3:]])
    assert _stored("scoring_batch_archives") == 0
    for batch_id in (ids[0], ids[2]):
        assert _rows(batch_id) == rows[batch_id]
    restored = _snapshot(ids)
    assert restored.pop(ids[1]) is None
    before.pop(ids[1])
    assert restored == before


def test_referenced_batches_stay_live_until_the_reference_goes(database):
    _create_production_shape(database)
    _passes(5)
    ids = _batch_ids()
    with transaction() as con:
        con.execute(
            "INSERT INTO recommendation_runs(id,policy,policy_version,candidate_count) VALUES('run-1','p','1',0)"
        )
        con.execute(
            "INSERT INTO recommendation_run_evidence_scoring_batches VALUES('run-1',?)", (ids[0],)
        )
        con.execute("UPDATE candidates SET score_batch_id=? WHERE title='Already Read'", (ids[1],))
    assert scoring_archive.pack_next_group() == 0
    with transaction() as con:
        con.execute("DELETE FROM recommendation_runs WHERE id='run-1'")
        con.execute("UPDATE candidates SET score_batch_id=NULL WHERE title='Already Read'")
    assert scoring_archive.pack_next_group() == 3


def test_erasing_a_book_rewrites_only_what_mentions_it(database):
    _create_production_shape(database)
    _passes(1)
    with transaction() as con:
        erased = _candidate(con, "Forgettable Secret Volume", "Q. Hidden")
    _passes(1, start=1)
    with transaction() as con:
        con.execute("UPDATE candidates SET status='dismissed', score_batch_id=NULL WHERE id=?", (erased,))
    _passes(3, start=2)
    ids = _batch_ids()
    before = _snapshot(ids)
    assert scoring_archive.pack_next_group() == 3
    assert "Forgettable Secret Volume" in _everything_archived_as_text()

    with transaction() as con:
        result = purge_recommendation_evidence(con, candidate_ids=[erased])

    assert result["scoring_batches_removed"] == 1
    after = _snapshot(ids)
    assert after[ids[1]] is None
    assert {k: v for k, v in after.items() if k != ids[1]} == {
        k: v for k, v in before.items() if k != ids[1]
    }
    assert _stored("scoring_batch_archives") == 0
    assert _stored("scoring_batch_archive_keys") == 0
    # The survivors compress again once a whole group is waiting.
    assert scoring_archive.pack_next_group() == 0
    _passes(1, start=5)
    assert scoring_archive.pack_next_group() == 3
    assert "Forgettable Secret Volume" not in _everything_archived_as_text()


def test_erasing_a_read_drops_archives_without_expanding_them(database, monkeypatch):
    rated_id, *_ = _create_production_shape(database)
    _passes(5)
    assert scoring_archive.pack_next_group() == 3
    assert "A Favorite" in _everything_archived_as_text()
    monkeypatch.setattr(scoring_archive, "_expand", lambda *_: pytest.fail("expanded"))

    with transaction() as con:
        result = purge_recommendation_evidence(con, read_ids=[rated_id])

    assert result["scoring_batches_removed"] == 5
    for table in (
        "scoring_batches",
        "scoring_batch_archives",
        "scoring_batch_archived",
        "scoring_batch_archive_keys",
        "scoring_batch_archive_vectors",
        "scoring_batch_archive_shelf_matches",
        "recommendation_evidence_vectors",
    ):
        assert _stored(table) == 0, table


def test_removing_a_shelf_item_reaches_archived_shelf_boosts(database):
    _create_production_shape(database)
    _passes(1)
    _shelve("A New Book", "N. Writer")
    _passes(1, start=1)
    with transaction() as con:
        con.execute("DELETE FROM goodreads_shelf_items")
    _passes(3, start=2)
    ids = _batch_ids()
    assert scoring_archive.pack_next_group() == 3
    assert _stored("scoring_batch_archive_shelf_matches")

    with transaction() as con:
        purge_recommendation_evidence(
            con,
            shelf_items=[{"title": "A New Book", "author": "N. Writer", "source": "goodreads_rss"}],
        )

    remaining = _snapshot(ids)
    assert remaining[ids[1]] is None
    assert remaining[ids[0]] is not None and remaining[ids[2]] is not None
    assert _stored("scoring_batch_archive_shelf_matches") == 0


def test_clearing_history_leaves_no_archive(database):
    _create_production_shape(database)
    _passes(5)
    assert scoring_archive.pack_next_group() == 3
    with transaction() as con:
        assert purge_recommendation_evidence(con, clear_all_evidence=True)[
            "scoring_batches_removed"
        ] == 5
    assert _stored("scoring_batch_archives") == 0
    assert _stored("recommendation_evidence_vectors") == 0


def test_retention_and_rotation_drop_archives_only_when_enabled(database):
    _create_production_shape(database)
    _passes(8)
    assert scoring_archive.pack_next_group() == 3
    assert scoring_archive.pack_next_group() == 3
    ids = [*_archived_ids(), *_batch_ids()]

    with transaction() as con:
        rotate_recommendation_evidence_if_needed(con, max_bytes=1)
    assert _stored("scoring_batch_archives") == 2

    with transaction() as con:
        con.execute("INSERT INTO settings(key,value,secret) VALUES(?,'1',0)",
                    (decision_evidence.EVIDENCE_ROTATION_ENABLED_KEY,))
        # Just over the high watermark: only the oldest archive has to go.
        used = con.execute("SELECT used_bytes FROM recommendation_evidence_budget").fetchone()[0]
        result = rotate_recommendation_evidence_if_needed(con, max_bytes=int(used * 1.2))
    assert result["rotated_scoring_batches"] == 3
    assert _archived_ids() == ids[3:6]

    result = run_storage_maintenance(force=True, max_duration_seconds=None)
    assert result["telemetry"]["pruned_scoring_batches"] == 4
    assert _stored("scoring_batch_archives") == 0
    assert _batch_ids() == ids[-1:]


def _archived_ids():
    with connect() as con:
        return [
            row[0]
            for row in con.execute("SELECT batch_id FROM scoring_batch_archived ORDER BY captured_at")
        ]


def test_a_failed_archive_changes_nothing(database, monkeypatch):
    _create_production_shape(database)
    _passes(5)
    ids = _batch_ids()
    before = _snapshot(ids)
    used = _used_bytes()
    monkeypatch.setattr(
        scoring_archive, "_segments", lambda _blob, sizes: (b"wrong" for _ in sizes)
    )
    with pytest.raises(ValueError, match="verification"):
        scoring_archive.pack_next_group()
    monkeypatch.undo()
    assert _batch_ids() == ids
    assert _snapshot(ids) == before
    assert _used_bytes() == used


def test_a_damaged_batch_stays_live_and_does_not_stall_the_backlog(database):
    _create_production_shape(database)
    _passes(6)
    ids = _batch_ids()
    with transaction() as con:
        con.execute("DROP TRIGGER scoring_batches_immutable")
        con.execute("UPDATE scoring_batches SET payload=x'00' WHERE id=?", (ids[1],))
    assert scoring_archive.pack_next_group() == 3
    assert _batch_ids() == [ids[1], *ids[4:]]
    assert _archived_ids() == [ids[0], ids[2], ids[3]]


def test_group_is_capped_by_raw_bytes(database, monkeypatch):
    _create_production_shape(database)
    _passes(5)
    monkeypatch.setattr(scoring_archive, "SCORING_ARCHIVE_GROUP_RAW_BYTES", 1)
    assert scoring_archive.pack_next_group() == 1


def test_maintenance_step_archives_without_retention_opt_in(database):
    _create_production_shape(database)
    _passes(5)
    assert not decision_evidence.is_storage_retention_enabled()
    assert backups.run_scoring_archive_step() == 3
    assert json.dumps(_stored("scoring_batch_archives")) == "1"


@pytest.mark.parametrize("auto_vacuum", ["NONE", "INCREMENTAL"])
def test_maintenance_shrinks_the_file(database, monkeypatch, auto_vacuum):
    monkeypatch.setattr(backups, "ARCHIVE_COMPACT_MIN_FREE_BYTES", 1)
    _create_production_shape(database)
    _passes(5)
    with connect() as con:
        con.execute(f"PRAGMA auto_vacuum={auto_vacuum}")
        con.commit()
        con.execute("VACUUM")
        # Stand in for the space that a large backlog gives back.
        con.execute("CREATE TABLE filler(data BLOB)")
        con.execute("INSERT INTO filler VALUES(zeroblob(8000000))")
        con.commit()
        con.execute("DROP TABLE filler")
    size = Path(database).stat().st_size

    assert backups.run_scoring_archive_step() == 3
    assert backups.run_scoring_archive_step() == 0

    with connect() as con:
        assert con.execute("PRAGMA auto_vacuum").fetchone()[0] == 2
    assert Path(database).stat().st_size < size - 7_000_000


@pytest.mark.parametrize("erase", [False, True])
def test_an_interrupted_archive_is_consistent_and_resumes(database, monkeypatch, erase):
    _create_production_shape(database)
    with transaction() as con:
        erased = _candidate(con, "Forgettable Secret Volume", "Q. Hidden")
    _passes(1)
    with transaction() as con:
        con.execute("UPDATE candidates SET status='dismissed', score_batch_id=NULL WHERE id=?", (erased,))
    _passes(4, start=1)
    ids = _batch_ids()
    before = _snapshot(ids)

    def stop(_seconds):
        raise KeyboardInterrupt

    # Stop after the archive and the first live delete have committed.
    monkeypatch.setattr(scoring_archive.time, "sleep", stop)
    with pytest.raises(KeyboardInterrupt):
        scoring_archive.pack_next_group()
    monkeypatch.undo()
    monkeypatch.setattr(scoring_archive, "SCORING_ARCHIVE_GROUP_SIZE", 3)
    monkeypatch.setattr(scoring_archive, "SCORING_ARCHIVE_KEEP_NEWEST", 2)
    assert _batch_ids() == ids[1:]
    assert _archived_ids() == ids[:3]
    assert _snapshot(ids) == before

    if erase:
        with transaction() as con:
            result = purge_recommendation_evidence(con, candidate_ids=[erased])
        assert result["scoring_batches_removed"] == 1
        assert _snapshot(ids) == {**before, ids[0]: None}
        assert _stored("scoring_batch_archives") == 0
    else:
        assert scoring_archive.pack_next_group() == 2
        assert _batch_ids() == ids[3:]
        assert _snapshot(ids) == before


def test_a_damaged_archive_does_not_block_erasing_a_book(database):
    _create_production_shape(database)
    with transaction() as con:
        erased = _candidate(con, "Forgettable Secret Volume", "Q. Hidden")
    _passes(1)
    with transaction() as con:
        con.execute(
            "UPDATE candidates SET status='dismissed', score_batch_id=NULL WHERE id=?", (erased,)
        )
    _passes(4, start=1)
    assert scoring_archive.pack_next_group() == 3
    with transaction() as con:
        con.execute(
            "UPDATE scoring_batch_archives SET compressed=substr(compressed,1,length(compressed)/2)"
        )
        purge_recommendation_evidence(con, candidate_ids=[erased])

    assert _stored("scoring_batch_archives") == 0
    assert _stored("scoring_batch_archive_keys") == 0
    with connect() as con:
        assert con.execute("PRAGMA foreign_key_check").fetchall() == []


def test_compaction_waits_quietly_for_free_disk_space(database, monkeypatch):
    monkeypatch.setattr(backups, "ARCHIVE_COMPACT_MIN_FREE_BYTES", 1)
    _create_production_shape(database)
    _passes(5)
    with connect() as con:
        con.execute("PRAGMA auto_vacuum=NONE")
        con.commit()
        con.execute("VACUUM")
        con.execute("CREATE TABLE filler(data BLOB)")
        con.execute("INSERT INTO filler VALUES(zeroblob(8000000))")
        con.commit()
        con.execute("DROP TABLE filler")
    calls = []
    monkeypatch.setattr(backups, "compact_database", lambda: calls.append(1))
    usage = backups.shutil.disk_usage(Path(database).parent)
    assert backups.run_scoring_archive_step() == 3

    monkeypatch.setattr(backups.shutil, "disk_usage", lambda _path: usage._replace(free=1))
    assert backups.run_scoring_archive_step() == 0
    assert calls == []
    monkeypatch.setattr(backups.shutil, "disk_usage", lambda _path: usage._replace(free=10**12))
    assert backups.run_scoring_archive_step() == 0
    assert calls == [1]


def test_quiesce_interrupts_scoring_archive_compression_without_holding_connection(
    database, monkeypatch
):
    _create_production_shape(database)
    _passes(5)
    ids = _batch_ids()
    before = _snapshot(ids)
    lock = database_lock(Path(database))
    monkeypatch.setattr(settings, "backup_interval_hours", 0)
    monkeypatch.setattr(backups, "maintenance_is_due", lambda now=None: False)

    real_compressor_cls = scoring_archive.lzma.LZMACompressor
    entered_compress = threading.Event()
    connection_held_during_compress: list[bool] = []

    class _ObservingCompressor:
        def __init__(self, *args, **kwargs):
            self._inner = real_compressor_cls(*args, **kwargs)

        def compress(self, data: bytes) -> bytes:
            tid = threading.get_ident()
            with lock._condition:
                connection_held_during_compress.append(
                    lock._connections_by_thread.get(tid, 0) > 0
                )
            entered_compress.set()
            # Give the concurrent quiesce thread a chance to signal while compressing.
            time.sleep(0.05)
            return self._inner.compress(data)

        def flush(self) -> bytes:
            return self._inner.flush()

    monkeypatch.setattr(scoring_archive.lzma, "LZMACompressor", _ObservingCompressor)

    worker_errors: list[BaseException] = []

    def run_scheduler():
        try:
            backups._run_scheduled_profile_backup("legacy")
        except BaseException as exc:
            worker_errors.append(exc)

    worker = threading.Thread(target=run_scheduler)
    worker.start()
    try:
        assert entered_compress.wait(timeout=5.0)
        start = time.monotonic()
        with lock.quiesce(timeout=2.0) as deadline:
            with lock.exclusive(deadline):
                elapsed = time.monotonic() - start
        assert elapsed < 1.5
    finally:
        worker.join(timeout=5.0)

    assert not worker.is_alive()
    assert worker_errors == []
    assert connection_held_during_compress
    assert not any(connection_held_during_compress)
    assert _stored("scoring_batch_archives") == 0
    assert _batch_ids() == ids
    assert _snapshot(ids) == before

    # Subsequent uncontended step completes normally.
    monkeypatch.setattr(scoring_archive.lzma, "LZMACompressor", real_compressor_cls)
    assert backups.run_scoring_archive_step() == 3


def test_quiesce_interrupts_throttled_live_row_deletes_and_resumes_cleanly(
    database, monkeypatch
):
    _create_production_shape(database)
    _passes(5)
    ids = _batch_ids()
    before = _snapshot(ids)
    lock = database_lock(Path(database))
    monkeypatch.setattr(settings, "backup_interval_hours", 0)
    monkeypatch.setattr(backups, "maintenance_is_due", lambda now=None: False)
    monkeypatch.setattr(scoring_archive, "SCORING_ARCHIVE_DELETE_PAUSE_SECONDS", 1.5)

    real_sleep = scoring_archive.time.sleep
    entered_delete_pause = threading.Event()

    def observing_sleep(seconds: float) -> None:
        entered_delete_pause.set()
        real_sleep(seconds)

    monkeypatch.setattr(scoring_archive.time, "sleep", observing_sleep)

    worker_errors: list[BaseException] = []

    def run_scheduler():
        try:
            backups._run_scheduled_profile_backup("legacy")
        except BaseException as exc:
            worker_errors.append(exc)

    worker = threading.Thread(target=run_scheduler)
    worker.start()
    try:
        assert entered_delete_pause.wait(timeout=5.0)
        start = time.monotonic()
        with lock.quiesce(timeout=2.0) as deadline:
            with lock.exclusive(deadline):
                elapsed = time.monotonic() - start
        assert elapsed < 0.75
    finally:
        worker.join(timeout=5.0)

    assert not worker.is_alive()
    assert worker_errors == []
    assert _stored("scoring_batch_archives") == 1
    assert _batch_ids() == ids[1:]
    assert _snapshot(ids) == before

    # Resuming on the next poll finishes deleting the remaining live rows.
    monkeypatch.setattr(scoring_archive, "SCORING_ARCHIVE_DELETE_PAUSE_SECONDS", 0)
    assert backups.run_scoring_archive_step() == 2
    assert _batch_ids() == ids[3:]
    assert _snapshot(ids) == before


def test_scheduled_compaction_runs_outside_scheduler_guard_and_skips_when_backup_lock_busy(
    database, monkeypatch, caplog
):
    monkeypatch.setattr(backups, "ARCHIVE_COMPACT_MIN_FREE_BYTES", 1)
    monkeypatch.setattr(settings, "backup_interval_hours", 0)
    monkeypatch.setattr(backups, "maintenance_is_due", lambda now=None: False)
    _create_production_shape(database)
    _passes(5)
    with connect() as con:
        con.execute("PRAGMA auto_vacuum=NONE")
        con.commit()
        con.execute("VACUUM")
        con.execute("CREATE TABLE filler(data BLOB)")
        con.execute("INSERT INTO filler VALUES(zeroblob(8000000))")
        con.commit()
        con.execute("DROP TABLE filler")

    # Archive the backlog first so the next poll triggers post-archive compaction.
    assert backups.run_scoring_archive_step() == 3

    live_path = Path(database)
    lock = database_lock(live_path)
    real_compact = backups.compact_database
    active_schedulers_during_compact: list[int] = []

    def observing_compact():
        with lock._condition:
            active_schedulers_during_compact.append(len(lock._active_schedulers))
        return real_compact()

    monkeypatch.setattr(backups, "compact_database", observing_compact)
    caplog.set_level("WARNING", logger="afterword_engine.backups")

    # Simulate a concurrent restore_backup() holding _profile_backup_lock in another thread.
    worker_errors: list[BaseException] = []
    worker_results: list[object] = []

    def run_scheduler():
        try:
            worker_results.append(backups._run_scheduled_profile_backup("legacy"))
        except BaseException as exc:
            worker_errors.append(exc)

    with backups._profile_backup_lock(live_path):
        worker = threading.Thread(target=run_scheduler)
        worker.start()
        worker.join(timeout=5.0)

    assert not worker.is_alive()
    assert worker_errors == []
    assert worker_results == [None]
    assert active_schedulers_during_compact == [0]
    assert not [record for record in caplog.records if record.levelno >= 40]
    with connect() as con:
        assert con.execute("PRAGMA auto_vacuum").fetchone()[0] == 0

    # Once the backup lock is free, scheduled post-archive compaction succeeds.
    assert backups._run_scheduled_profile_backup("legacy") is None
    assert active_schedulers_during_compact == [0, 0]
    with connect() as con:
        assert con.execute("PRAGMA auto_vacuum").fetchone()[0] == 2


@pytest.mark.parametrize("hold_mode", ["active_string", "unreadable_true"])
def test_scheduled_profile_backup_enforces_recovery_hold_when_interval_disabled(
    database, monkeypatch, hold_mode
):
    _create_production_shape(database)
    _passes(5)
    monkeypatch.setattr(settings, "backup_interval_hours", 0)
    monkeypatch.setattr(backups, "maintenance_is_due", lambda now=None: True)

    if hold_mode == "active_string":
        with transaction() as con:
            con.execute(
                "INSERT OR REPLACE INTO settings(key,value,secret) VALUES(?,?,0)",
                (backups.RECOVERY_HOLD_KEY, "2026-01-01T00:00:00+00:00"),
            )
    else:
        monkeypatch.setattr(backups, "_recovery_hold_value", lambda: True)

    maintenance_calls: list[int] = []
    archive_calls: list[int] = []
    compact_calls: list[int] = []
    monkeypatch.setattr(
        backups, "run_scheduled_maintenance", lambda *a, **kw: maintenance_calls.append(1) or {}
    )
    monkeypatch.setattr(
        backups, "run_scoring_archive_step", lambda *a, **kw: archive_calls.append(1) or 0
    )
    monkeypatch.setattr(
        backups, "_compact_after_archiving", lambda *a, **kw: compact_calls.append(1)
    )

    assert backups._run_scheduled_profile_backup("legacy") is None
    assert maintenance_calls == []
    assert archive_calls == []
    assert compact_calls == []
    assert _stored("scoring_batch_archives") == 0


def test_run_scoring_archive_step_stops_before_vacuum_and_checkpoint_when_stopped(
    database, monkeypatch
):
    stop = threading.Event()
    vacuum_calls: list[int] = []
    checkpoint_calls: list[int] = []

    def fake_pack_next_group(should_stop=None):
        assert should_stop is not None
        assert not should_stop()
        stop.set()
        assert should_stop()
        return 3

    monkeypatch.setattr(scoring_archive, "pack_next_group", fake_pack_next_group)
    monkeypatch.setattr(
        backups, "_reclaim_incremental_pages_step", lambda *a, **kw: vacuum_calls.append(1) or 0
    )
    monkeypatch.setattr(
        backups, "_checkpoint_wal_unlocked", lambda *a, **kw: checkpoint_calls.append(1)
    )

    assert backups.run_scoring_archive_step(stop=stop) == 3
    assert vacuum_calls == []
    assert checkpoint_calls == []

