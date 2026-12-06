"""Compatibility tests for profile snapshots with and without sidecar manifests."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import json
from pathlib import Path
import shutil
import stat

import pytest

from afterword_engine import backups, snapshot_manifests
from afterword_engine.config import settings
from afterword_engine.database import initialize, private_setting, transaction
from afterword_engine.secrets import installation_key_path, seal


@pytest.fixture()
def database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    monkeypatch.setattr(settings, "backup_interval_hours", 24)
    monkeypatch.setattr(settings, "backup_retention_count", 7)
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)
    initialize(seed_demo=False)
    return tmp_path


def _clone_snapshot_without_manifest(
    backup_dir: Path, source_id: str, target_id: str
) -> Path:
    src_sqlite = backup_dir / f"{source_id}.sqlite3"
    src_key = backup_dir / f"{source_id}.secret.key"
    dst_sqlite = backup_dir / f"{target_id}.sqlite3"
    dst_key = backup_dir / f"{target_id}.secret.key"
    shutil.copyfile(src_sqlite, dst_sqlite)
    dst_sqlite.chmod(0o600)
    if src_key.is_file():
        shutil.copyfile(src_key, dst_key)
        dst_key.chmod(0o600)
    (backup_dir / f"{target_id}.manifest.json").unlink(missing_ok=True)
    return dst_sqlite


def test_snapshot_manifests_store_0600_metadata_and_list_mixed_snapshots_without_sqlite(
    database: Path, monkeypatch: pytest.MonkeyPatch
):
    with transaction() as con:
        con.execute("DELETE FROM reads")
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM sources")
        con.execute(
            "INSERT INTO sources(name,kind,url,enabled,is_default) VALUES(?,?,?,?,?)",
            ("Source One", "rss", "https://example.com/feed.xml", 1, 0),
        )
        source_id = con.execute("SELECT id FROM sources LIMIT 1").fetchone()["id"]
        con.execute(
            "INSERT INTO reads(title,author,rating,source) VALUES(?,?,?,?),(?,?,?,?)",
            ("Read A", "Author A", 5, "manual", "Read B", "Author B", 4, "manual"),
        )
        con.execute(
            "INSERT INTO candidates(title,author,normalized_key,source_id,status) "
            "VALUES(?,?,?,?,?),(?,?,?,?,?),(?,?,?,?,?),(?,?,?,?,?)",
            (
                "Saved Pick",
                "Author 1",
                "saved pick::author 1",
                source_id,
                "saved",
                "Imported Pick",
                "Author 2",
                "imported pick::author 2",
                source_id,
                "imported",
                "Recommended Only",
                "Author 3",
                "recommended only::author 3",
                source_id,
                "recommended",
                "Passed Pick",
                "Author 4",
                "passed pick::author 4",
                source_id,
                "rejected",
            ),
        )

    manual = backups.create_backup()
    assert manual["trigger"] == "manual"
    assert manual["reads_count"] == 2
    assert manual["shortlist_count"] == 2
    assert manual["sources_count"] == 1

    backup_dir = database / "backups"
    manifest_path = backup_dir / f"{manual['id']}.manifest.json"
    assert manifest_path.is_file()
    assert stat.S_IMODE(manifest_path.stat().st_mode) == 0o600
    manifest_text = manifest_path.read_text(encoding="utf-8")
    assert str(database) not in manifest_text
    assert "secret.key" not in manifest_text

    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,rating,source) VALUES(?,?,?,?)",
            ("Read C", "Author C", 5, "manual"),
        )
    scheduled = backups.create_backup(trigger="scheduled")
    assert scheduled["trigger"] == "scheduled"
    assert scheduled["reads_count"] == 3

    restore_result = backups.restore_backup(manual["id"])
    safety = restore_result["safety_backup"]
    assert safety["trigger"] == "safety"
    assert safety["reads_count"] == 3
    safety_manifest = backup_dir / f"{safety['id']}.manifest.json"
    assert safety_manifest.is_file()
    assert stat.S_IMODE(safety_manifest.stat().st_mode) == 0o600

    # Add pre-manifest (absent), 0-byte, corrupt JSON, oversized, non-dict, and symlink manifests.
    no_manifest_id = "bookward-20240101T000000Z-11111111"
    empty_manifest_id = "bookward-20240102T000000Z-22222222"
    corrupt_manifest_id = "bookward-20240103T000000Z-33333333"
    oversized_manifest_id = "bookward-20240104T000000Z-44444444"
    list_manifest_id = "bookward-20240105T000000Z-55555555"
    symlink_manifest_id = "bookward-20240106T000000Z-66666666"

    for fallback_id in (
        no_manifest_id,
        empty_manifest_id,
        corrupt_manifest_id,
        oversized_manifest_id,
        list_manifest_id,
        symlink_manifest_id,
    ):
        _clone_snapshot_without_manifest(backup_dir, manual["id"], fallback_id)

    (backup_dir / f"{empty_manifest_id}.manifest.json").write_bytes(b"")
    (backup_dir / f"{corrupt_manifest_id}.manifest.json").write_text(
        "{not-valid-json", encoding="utf-8"
    )
    (backup_dir / f"{oversized_manifest_id}.manifest.json").write_text(
        "x" * (snapshot_manifests.MANIFEST_MAX_BYTES + 16), encoding="utf-8"
    )
    (backup_dir / f"{list_manifest_id}.manifest.json").write_text(
        "[1, 2, 3]", encoding="utf-8"
    )
    outside_target = database / "outside-manifest.json"
    outside_target.write_text(
        json.dumps(
            {
                "version": 1,
                "trigger": "manual",
                "reads_count": 99,
                "shortlist_count": 99,
                "sources_count": 99,
            }
        ),
        encoding="utf-8",
    )
    (backup_dir / f"{symlink_manifest_id}.manifest.json").symlink_to(outside_target)

    def forbid_sqlite_connect(*_args, **_kwargs):
        raise AssertionError("list_backups must read manifests without opening SQLite")

    monkeypatch.setattr(backups.sqlite3, "connect", forbid_sqlite_connect)
    listed = {item["id"]: item for item in backups.list_backups()}

    assert listed[manual["id"]]["trigger"] == "manual"
    assert listed[manual["id"]]["reads_count"] == 2
    assert listed[manual["id"]]["shortlist_count"] == 2
    assert listed[manual["id"]]["sources_count"] == 1
    assert listed[scheduled["id"]]["trigger"] == "scheduled"
    assert listed[scheduled["id"]]["reads_count"] == 3
    assert listed[safety["id"]]["trigger"] == "safety"
    assert listed[safety["id"]]["reads_count"] == 3

    for fallback_id in (
        no_manifest_id,
        empty_manifest_id,
        corrupt_manifest_id,
        oversized_manifest_id,
        list_manifest_id,
        symlink_manifest_id,
    ):
        assert listed[fallback_id]["trigger"] == "unknown"
        assert listed[fallback_id]["reads_count"] is None
        assert listed[fallback_id]["shortlist_count"] is None
        assert listed[fallback_id]["sources_count"] is None


def test_backup_cadence_and_status_compatibility_across_backups_with_and_without_manifests(
    database: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(settings, "backup_interval_hours", 24)
    template = backups.create_backup()
    backup_dir = database / "backups"

    # Remove the template backup and leave only a pre-manifest snapshot from 2 hours ago.
    now = datetime(2026, 11, 28, 18, 0, 0, tzinfo=UTC)
    two_hours_ago = now - timedelta(hours=2)
    legacy_recent_id = f"bookward-{two_hours_ago.strftime('%Y%m%dT%H%M%SZ')}-aaaa1111"
    _clone_snapshot_without_manifest(backup_dir, template["id"], legacy_recent_id)
    for suffix in (".sqlite3", ".secret.key", ".manifest.json"):
        (backup_dir / f"{template['id']}{suffix}").unlink(missing_ok=True)

    # Pre-manifest ("unknown") snapshot counts as a regular snapshot so upgrade does NOT
    # trigger a redundant scheduled backup before backup_interval_hours elapses.
    assert backups.backup_is_due(now=now) is False
    status_recent = backups.backup_status()
    assert status_recent["last_success_at"] == two_hours_ago.isoformat()
    assert (
        status_recent["next_backup_at"]
        == (two_hours_ago + timedelta(hours=24)).isoformat()
    )

    # When the pre-manifest snapshot is >24h old, even a brand-new safety snapshot (5m ago)
    # must NOT postpone scheduled backups!
    five_mins_later = two_hours_ago + timedelta(hours=25)
    safety_dt = five_mins_later - timedelta(minutes=5)
    safety_id = f"bookward-{safety_dt.strftime('%Y%m%dT%H%M%SZ')}-bbbb2222"
    safety_sqlite = _clone_snapshot_without_manifest(
        backup_dir, legacy_recent_id, safety_id
    )
    snapshot_manifests.write_snapshot_manifest(
        safety_sqlite,
        trigger="safety",
        created_at=safety_dt.isoformat(),
        counts={"reads_count": 0, "shortlist_count": 0, "sources_count": 0},
    )

    assert backups.backup_is_due(now=five_mins_later) is True
    status_overdue = backups.backup_status()
    assert status_overdue["last_success_at"] == two_hours_ago.isoformat()


def test_restore_and_interrupted_recovery_compatibility_for_backups_with_and_without_manifests(
    database: Path,
):
    backup_dir = database / "backups"

    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,rating,source) VALUES(?,?,?,?)",
            ("Pre-manifest Book", "Author Legacy", 5, "manual"),
        )
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES(?,?,1)",
            ("legacy_snap_cred", seal("pre-manifest-stored-val")),
        )
    created = backups.create_backup()
    pre_manifest_id = "bookward-20251215T103000Z-feed1234"
    _clone_snapshot_without_manifest(backup_dir, created["id"], pre_manifest_id)
    for suffix in (".sqlite3", ".secret.key", ".manifest.json"):
        (backup_dir / f"{created['id']}{suffix}").unlink(missing_ok=True)

    # Mutate live DB + rotate key, then restore the pre-manifest backup.
    Path(settings.db).unlink()
    Path(f"{settings.db}-wal").unlink(missing_ok=True)
    Path(f"{settings.db}-shm").unlink(missing_ok=True)
    installation_key_path().unlink()
    initialize(seed_demo=False)
    with transaction() as con:
        con.execute(
            "INSERT INTO reads(title,author,rating,source) VALUES(?,?,?,?)",
            ("Newer Unwanted Book", "Author New", 2, "manual"),
        )

    restored = backups.restore_backup(pre_manifest_id)
    assert restored["restored_backup"] == pre_manifest_id
    assert restored["safety_backup"]["trigger"] == "safety"
    assert (backup_dir / f"{restored['safety_backup']['id']}.manifest.json").is_file()
    assert not (backup_dir / f"{pre_manifest_id}.manifest.json").exists()
    assert private_setting("legacy_snap_cred") == "pre-manifest-stored-val"

    # Simulate an interrupted pre-upgrade restore whose safety_backup is pre-manifest (no .manifest.json).
    live_key_before_crash = installation_key_path().read_bytes()
    backups._write_restore_journal(
        backup_dir / f"{pre_manifest_id}.sqlite3",
        backup_dir / f"{restored['safety_backup']['id']}.sqlite3",
        preserve_live_key=True,
    )
    assert backups.has_restore_journal()
    assert backups.recover_interrupted_restore() is True
    assert not backups.has_restore_journal()
    assert installation_key_path().read_bytes() == live_key_before_crash
    assert private_setting("legacy_snap_cred") == "pre-manifest-stored-val"

    # Simulate an unrecoverable restore journal (fenced profile) and verify restoring
    # the pre-manifest snapshot clears recovery mode without needing a .manifest.json.
    journal = backups._restore_journal_path()
    journal.write_text(
        json.dumps(
            {
                "safety_backup": "bookward-20250101T000000Z-deadbeef",
                "selected_backup": pre_manifest_id,
                "had_key_file": True,
            }
        ),
        encoding="utf-8",
    )
    journal.chmod(0o600)
    assert backups.has_restore_journal()

    fenced_recovery = backups.restore_backup(pre_manifest_id)
    assert fenced_recovery["restored_backup"] == pre_manifest_id
    assert fenced_recovery["safety_backup"]["id"] == pre_manifest_id
    assert fenced_recovery["safety_backup"]["trigger"] == "unknown"
    assert not backups.has_restore_journal()


def test_retention_pruning_across_mixed_manifest_and_manifestless_backups_and_safety_bucket(
    database: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(settings, "backup_retention_count", 4)
    backup_dir = database / "backups"

    base = backups.create_backup()
    old_manifestless_1 = "bookward-20250101T000000Z-10000001"
    old_manifestless_2 = "bookward-20250102T000000Z-10000002"
    _clone_snapshot_without_manifest(backup_dir, base["id"], old_manifestless_1)
    _clone_snapshot_without_manifest(backup_dir, base["id"], old_manifestless_2)
    for suffix in (".sqlite3", ".secret.key", ".manifest.json"):
        (backup_dir / f"{base['id']}{suffix}").unlink(missing_ok=True)

    # Plant an orphaned manifest with no .sqlite3 file to verify orphan cleanup.
    orphan_manifest = backup_dir / "bookward-20240101T000000Z-99999999.manifest.json"
    orphan_manifest.write_text('{"version":1,"trigger":"manual"}', encoding="utf-8")
    orphan_manifest.chmod(0o600)

    # Create 3 manifest-bearing regular backups (total 5 regular = 3 manifest + 2 manifestless).
    manifest_regular_ids: list[str] = []
    for idx in range(3):
        with transaction() as con:
            con.execute(
                "INSERT INTO reads(title,author,rating,source) VALUES(?,?,?,?)",
                (f"Book {idx}", "Writer", 4, "manual"),
            )
        snap = backups.create_backup(
            trigger="scheduled" if idx % 2 == 0 else "manual"
        )
        manifest_regular_ids.append(snap["id"])

    # Oldest manifestless backup (old_manifestless_1) expired, while newer manifestless
    # backup (old_manifestless_2) + 3 manifest backups remain (4 total in regular bucket).
    assert not orphan_manifest.exists()
    listed_ids = {item["id"] for item in backups.list_backups()}
    assert listed_ids == set(manifest_regular_ids) | {old_manifestless_2}
    assert not (backup_dir / f"{old_manifestless_1}.sqlite3").exists()
    assert not (backup_dir / f"{old_manifestless_1}.secret.key").exists()

    # Perform 4 restores: all 4 regular backups (including old_manifestless_2) stay intact,
    # while safety backups bound at SAFETY_BACKUP_RETENTION_COUNT (3).
    safety_ids: list[str] = []
    for target_id in [old_manifestless_2, *manifest_regular_ids]:
        res = backups.restore_backup(target_id)
        safety_ids.append(res["safety_backup"]["id"])

    after_restores = backups.list_backups()
    regular_after = [item for item in after_restores if item["trigger"] != "safety"]
    safety_after = [item for item in after_restores if item["trigger"] == "safety"]
    assert {item["id"] for item in regular_after} == set(manifest_regular_ids) | {
        old_manifestless_2
    }
    assert len(safety_after) == backups.SAFETY_BACKUP_RETENTION_COUNT
    evicted_safety = safety_ids[0]
    assert not (backup_dir / f"{evicted_safety}.sqlite3").exists()
    assert not (backup_dir / f"{evicted_safety}.secret.key").exists()
    assert not (backup_dir / f"{evicted_safety}.manifest.json").exists()

    # Creating one more regular backup evicts old_manifestless_2 cleanly even without a .manifest.json.
    newest = backups.create_backup(trigger="manual")
    final_regular_ids = {
        item["id"] for item in backups.list_backups() if item["trigger"] != "safety"
    }
    assert final_regular_ids == set(manifest_regular_ids) | {newest["id"]}
    assert not (backup_dir / f"{old_manifestless_2}.sqlite3").exists()
    assert not (backup_dir / f"{old_manifestless_2}.secret.key").exists()

    # Expiring disabled/unregistered profile backups via expire_before cleans both regular
    # and safety buckets as well as all .manifest.json and .secret.key sidecars (#368/#269).
    future_cutoff = datetime.now(UTC) + timedelta(days=2)
    backups._prune_backups(expire_before=future_cutoff)
    assert backups.list_backups() == []
    assert list(backup_dir.glob("bookward-*")) == []


def test_snapshot_manifest_records_sorted_unreadable_secrets_and_key_check_without_leaking_keys(
    database: Path,
):
    from cryptography.fernet import Fernet

    stale_cipher = Fernet(Fernet.generate_key())
    readable_val = "live-readable-token-val"
    stale_nyt_val = "legacy-nyt-token-val"
    stale_lt_val = "legacy-lt-token-val"

    with transaction() as con:
        con.execute(
            "INSERT INTO settings(key,value,secret) VALUES(?,?,1),(?,?,1),(?,?,1) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value,secret=excluded.secret",
            (
                "librarr_api_key",
                seal(readable_val),
                "nyt_api_key",
                "fernet:" + stale_cipher.encrypt(stale_nyt_val.encode("utf-8")).decode("utf-8"),
                "association_librarything_api_key",
                "fernet:" + stale_cipher.encrypt(stale_lt_val.encode("utf-8")).decode("utf-8"),
            ),
        )
        con.execute(
            "CREATE TABLE IF NOT EXISTS llm_connections(id INTEGER PRIMARY KEY, secret TEXT)"
        )
        con.execute(
            "INSERT INTO llm_connections(id,secret) VALUES(1,?)",
            ("fernet:" + stale_cipher.encrypt(b"stale-llm-val").decode("utf-8"),),
        )

    created = backups.create_backup()
    assert created["unreadable_secrets_count"] == 3
    assert "key_check" not in created
    assert "unreadable_secrets" not in created

    backup_dir = database / "backups"
    manifest_path = backup_dir / f"{created['id']}.manifest.json"
    sidecar_path = backup_dir / f"{created['id']}.secret.key"
    assert stat.S_IMODE(manifest_path.stat().st_mode) == 0o600
    assert stat.S_IMODE(sidecar_path.stat().st_mode) == 0o600

    raw_manifest_text = manifest_path.read_text(encoding="utf-8")
    raw_sidecar_key = sidecar_path.read_bytes().strip()
    assert raw_sidecar_key.decode("ascii") not in raw_manifest_text
    assert readable_val not in raw_manifest_text
    assert stale_nyt_val not in raw_manifest_text
    assert stale_lt_val not in raw_manifest_text

    parsed = json.loads(raw_manifest_text)
    assert parsed["unreadable_secrets"] == [
        "association_librarything_api_key",
        "llm_connections:1",
        "nyt_api_key",
    ]
    assert parsed["key_check"].startswith("fernet:")
    assert (
        Fernet(raw_sidecar_key).decrypt(
            parsed["key_check"].removeprefix("fernet:").encode("utf-8")
        )
        == snapshot_manifests.SNAPSHOT_KEY_CHECK_PLAINTEXT
    )

    listed = {item["id"]: item for item in backups.list_backups()}
    assert listed[created["id"]]["unreadable_secrets_count"] == 3
    assert "key_check" not in listed[created["id"]]
    assert "unreadable_secrets" not in listed[created["id"]]

    # Symlink rejection for both manifest writer and generated-key sidecar writer.
    dummy_backup = backup_dir / "bookward-20261201T000000Z-abcd1234.sqlite3"
    outside_file = database / "outside-target.txt"
    outside_file.write_text("keep-safe", encoding="utf-8")
    symlink_manifest = backup_dir / "bookward-20261201T000000Z-abcd1234.manifest.json"
    symlink_manifest.symlink_to(outside_file)
    with pytest.raises(ValueError, match="symlink"):
        snapshot_manifests.write_snapshot_manifest(
            dummy_backup,
            trigger="manual",
            created_at="2026-12-01T00:00:00+00:00",
            counts={"reads_count": 0, "shortlist_count": 0, "sources_count": 0},
            unreadable_secrets=[],
            key_check=parsed["key_check"],
        )
    assert outside_file.read_text(encoding="utf-8") == "keep-safe"

    symlink_key = backup_dir / "bookward-20261201T000000Z-abcd1234.secret.key"
    symlink_key.symlink_to(outside_file)
    with pytest.raises(backups.BackupError, match="invalid"):
        backups._write_generated_key_sidecar(dummy_backup)
    assert outside_file.read_text(encoding="utf-8") == "keep-safe"

