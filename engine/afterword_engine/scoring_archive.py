"""Lossless compressed storage for old, unreferenced scoring batches.

Consecutive batches are nearly identical, so a group of them compressed as one
LZMA stream takes a few percent of the space. A group becomes one archive row
plus small indexes that let erasure, vector pruning and replay find its batches
without expanding it. Payloads and links are restored exactly on demand.
"""

from __future__ import annotations

import hashlib
import json
import logging
import lzma
import sqlite3
import time
import zlib
from collections.abc import Callable, Iterable, Iterator, Sequence
from typing import Any

from . import evidence_archive
from .database import connect, transaction

LOGGER = logging.getLogger(__name__)

SCORING_ARCHIVE_GROUP_SIZE = 20  # at most 62: erasure keys use one bit per member
SCORING_ARCHIVE_GROUP_RAW_BYTES = 200 * 1024 * 1024
# Recent batches stay live: scoring reuses the latest, and replay evidence for a
# just-served page may still be about to reference one of them.
SCORING_ARCHIVE_KEEP_NEWEST = 20
# Pause between per-batch deletes so that waiting writers get the write lock.
SCORING_ARCHIVE_DELETE_PAUSE_SECONDS = 0.2
_DELETE_PAUSE_SLICE_SECONDS = 0.02
# 16 MiB covers the preceding batch (about 8 MB); 32 MiB compresses no better
# and costs another 120 MB of memory.
_LZMA_FILTERS = [{"id": lzma.FILTER_LZMA2, "preset": 3, "dict_size": 16 * 1024 * 1024}]

_BATCH_COLUMNS = (
    "schema_version,capture_status,reason,captured_at,payload_encoding,payload_sha256,"
    "payload_bytes,read_count,candidate_count,vector_count,embedding_backend,"
    "embedding_model,shelf_evidence_indexed"
)

# A batch (aliased "b", keyed by {id}) that a candidate or a served run points to.
_REFERENCED_SQL = (
    "EXISTS (SELECT 1 FROM candidates c WHERE c.score_batch_id={id}) OR EXISTS "
    "(SELECT 1 FROM recommendation_run_evidence_scoring_batches l "
    "WHERE l.score_batch_id={id})"
)

# Archives, aliased "a", that nothing points to; retention and rotation may drop them.
UNREFERENCED_ARCHIVE_SQL = (
    "NOT EXISTS (SELECT 1 FROM scoring_batch_archived m WHERE m.archive_id=a.id AND ("
    + _REFERENCED_SQL.format(id="m.batch_id")
    + "))"
)


def has_archive_tables(connection) -> bool:
    return (
        connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='scoring_batch_archives'"
        ).fetchone()
        is not None
    )


def unarchived_vector_sql(connection, artifact_hash: str) -> str:
    """Extra condition for vector pruning: no archive uses the artifact."""

    if not has_archive_tables(connection):
        return ""
    return (
        " AND NOT EXISTS (SELECT 1 FROM scoring_batch_archive_vectors a "
        f"WHERE a.artifact_hash={artifact_hash})"
    )


def _next_group(connection, skip: set[str]) -> list[str]:
    """The oldest eligible batch ids, or nothing until a whole group is waiting.

    Reads no column stored after the payload: SQLite would walk every payload.
    Batches still awaiting the shelf index stay live, where erasure can scan them.
    """

    rows = connection.execute(
        "SELECT b.id FROM scoring_batches b WHERE b.id NOT IN "
        "(SELECT id FROM scoring_batches WHERE shelf_evidence_indexed=0 "
        "AND capture_status='complete') "
        f"AND NOT ({_REFERENCED_SQL.format(id='b.id')}) "
        "AND b.id NOT IN (SELECT batch_id FROM scoring_batch_archived) "
        "AND b.id NOT IN (SELECT id FROM scoring_batches "
        "ORDER BY captured_at DESC,rowid DESC LIMIT ?) "
        "ORDER BY b.captured_at,b.rowid",
        (SCORING_ARCHIVE_KEEP_NEWEST,),
    )
    group: list[str] = []
    for row in rows:
        if row[0] not in skip:
            group.append(row[0])
            if len(group) == SCORING_ARCHIVE_GROUP_SIZE:
                return group
    return []


def _read_batch(connection, batch_id: str) -> tuple[sqlite3.Row, bytes, dict[str, list]]:
    row = connection.execute(
        f"SELECT {_BATCH_COLUMNS},payload FROM scoring_batches WHERE id=?", (batch_id,)
    ).fetchone()
    if row is None:
        raise LookupError(f"Scoring batch {batch_id} is no longer live")
    raw = b""
    if row["capture_status"] == "complete":
        raw = zlib.decompress(row["payload"])
        if (
            row["payload_encoding"] != "zlib-json"
            or len(raw) != row["payload_bytes"]
            or hashlib.sha256(raw).hexdigest() != row["payload_sha256"]
        ):
            raise ValueError("Scoring batch payload does not match its recorded digest")

    def _rows(sql: str) -> list[list[Any]]:
        return [list(item) for item in connection.execute(sql, (batch_id,))]

    links = {
        "candidates": _rows(
            "SELECT candidate_id,score,identity_hash,input_content_hash "
            "FROM scoring_batch_candidates WHERE batch_id=? ORDER BY rowid"
        ),
        "reads": _rows("SELECT read_id FROM scoring_batch_reads WHERE batch_id=? ORDER BY read_id"),
        "vectors": _rows(
            "SELECT entity_type,entity_id,artifact_hash FROM scoring_batch_vectors "
            "WHERE batch_id=? ORDER BY entity_type,entity_id"
        ),
        "shelf": _rows(
            "SELECT key_kind,match_key,shelf_provider,candidate_id "
            "FROM scoring_batch_shelf_matches WHERE batch_id=? "
            "ORDER BY key_kind,match_key,shelf_provider,candidate_id"
        ),
    }
    return row, raw, links


def _segments(compressed: bytes, sizes: Iterable[int]) -> Iterator[bytes]:
    """Expand an archive one member at a time, holding only that member."""

    decompressor = lzma.LZMADecompressor()
    pending = compressed
    for size in sizes:
        parts: list[bytes] = []
        remaining = size
        while remaining:
            part = decompressor.decompress(pending, max_length=remaining)
            pending = b""
            if not part and (decompressor.needs_input or decompressor.eof):
                raise ValueError("Scoring batch archive is truncated")
            parts.append(part)
            remaining -= len(part)
        yield b"".join(parts)


def _never_stop() -> bool:
    return False


def _sleep_interruptible(seconds: float, should_stop: Callable[[], bool]) -> bool:
    """Sleep up to `seconds`, returning False early if `should_stop()` triggers."""

    if should_stop():
        return False
    if seconds <= 0:
        time.sleep(0)
        return not should_stop()
    deadline = time.monotonic() + seconds
    while True:
        if should_stop():
            return False
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return True
        time.sleep(min(_DELETE_PAUSE_SLICE_SECONDS, remaining))


def _delete_archived_live_rows(
    should_stop: Callable[[], bool] | None = None,
) -> int:
    """Delete the live copy of archived batches, one short transaction each.

    Until its turn a batch exists in both places, with identical content, so a
    crash loses nothing and the next pass carries on from here.
    """

    stop_check = _never_stop if should_stop is None else should_stop
    if stop_check():
        return 0
    unreferenced = f"NOT ({_REFERENCED_SQL.format(id='scoring_batches.id')})"
    con = connect()
    try:
        pending = [
            row[0]
            for row in con.execute(
                "SELECT id FROM scoring_batches WHERE id IN "
                f"(SELECT batch_id FROM scoring_batch_archived) AND {unreferenced} "
                "ORDER BY captured_at,rowid"
            )
        ]
    finally:
        con.close()
    deleted = 0
    for batch_id in pending:
        if stop_check():
            return deleted
        with transaction() as con:
            # Zeroing every freed page costs seconds per batch on a large file,
            # and the caller shrinks the file, which discards those pages.
            con.execute("PRAGMA secure_delete=FAST")
            deleted += con.execute(
                "DELETE FROM scoring_batches WHERE id=? AND id IN "
                f"(SELECT batch_id FROM scoring_batch_archived) AND {unreferenced}",
                (batch_id,),
            ).rowcount
        if not _sleep_interruptible(SCORING_ARCHIVE_DELETE_PAUSE_SECONDS, stop_check):
            return deleted
    return deleted


def pack_next_group(should_stop: Callable[[], bool] | None = None) -> int:
    """Move one group of old batches into an archive; return how many moved.

    Compression happens outside any write lock. One transaction stores the
    verified archive; the live rows are then deleted batch by batch.
    """

    stop_check = _never_stop if should_stop is None else should_stop
    if stop_check():
        return 0
    # Finish a group that an earlier crash or restart interrupted.
    finished = _delete_archived_live_rows(stop_check)
    if stop_check():
        return finished
    damaged: set[str] = set()
    while True:
        if stop_check():
            return finished
        con = connect()
        try:
            group = _next_group(con, damaged)
        finally:
            con.close()
        if not group:
            return finished
        members: list[tuple[Any, ...]] = []
        keys: dict[tuple[str, int], int] = {}
        shelf: dict[tuple[Any, ...], int] = {}
        vectors: set[str] = set()
        compressor = lzma.LZMACompressor(format=lzma.FORMAT_XZ, filters=_LZMA_FILTERS)
        parts: list[bytes] = []
        offset = raw_total = 0
        for position, batch_id in enumerate(group):
            if stop_check():
                return finished
            con = connect()
            try:
                row, raw, links = _read_batch(con, batch_id)
            except LookupError:
                return finished
            except (ValueError, zlib.error):
                # Leave a damaged batch as it is rather than rewrite or lose it.
                LOGGER.warning("Damaged scoring batch %s stays uncompressed", batch_id)
                damaged.add(batch_id)
                break
            finally:
                con.close()
            if stop_check():
                return finished
            if members and raw_total + len(raw) > SCORING_ARCHIVE_GROUP_RAW_BYTES:
                break
            raw_total += len(raw)
            segment = raw + json.dumps(links, separators=(",", ":")).encode()
            parts.append(compressor.compress(segment))
            members.append(
                (batch_id, position, *tuple(row)[:-1], offset, len(segment),
                 hashlib.sha256(segment).hexdigest())
            )
            offset += len(segment)
            bit = 1 << position
            entities = [("candidate", item[0]) for item in links["candidates"]]
            entities += [("read", item[0]) for item in links["reads"]]
            entities += [(item[0], item[1]) for item in links["vectors"]]
            for key in entities:
                keys[key] = keys.get(key, 0) | bit
            for item in links["shelf"]:
                shelf[tuple(item)] = shelf.get(tuple(item), 0) | bit
            vectors.update(item[2] for item in links["vectors"])
            if stop_check():
                return finished
        if not damaged.intersection(group):
            break
    if stop_check():
        return finished
    group = group[: len(members)]
    parts.append(compressor.flush())
    compressed = b"".join(parts)
    del parts, compressor
    if stop_check():
        return finished
    for member, segment in zip(members, _segments(compressed, [m[-2] for m in members])):
        if stop_check():
            return finished
        if hashlib.sha256(segment).hexdigest() != member[-1]:
            raise ValueError("Scoring batch archive failed verification")

    if stop_check():
        return finished
    # What the archive and its index rows occupy, for the evidence budget.
    stored_bytes = (
        len(compressed)
        + 400 * len(members)
        + 40 * len(keys)
        + 200 * len(vectors)
        + sum(2 * len(match[1]) + 80 for match in shelf)
    )
    with transaction() as con:
        if stop_check():
            return finished
        # Erasure, a new reference or another worker may have changed the group.
        if _next_group(con, damaged)[: len(group)] != group:
            return finished
        archive_id = con.execute(
            "INSERT INTO scoring_batch_archives(compressed,newest_captured_at,stored_bytes) "
            "VALUES(?,?,?)",
            (compressed, max(member[5] for member in members), stored_bytes),
        ).lastrowid
        marks = ",".join("?" for _ in range(len(members[0]) + 1))
        con.executemany(
            f"INSERT INTO scoring_batch_archived(batch_id,position,{_BATCH_COLUMNS},"
            f"segment_offset,segment_bytes,segment_sha256,archive_id) VALUES({marks})",
            [(*member, archive_id) for member in members],
        )
        con.executemany(
            "INSERT INTO scoring_batch_archive_keys(kind,entity_id,archive_id,mask) "
            "VALUES(?,?,?,?)",
            [(kind, entity_id, archive_id, mask) for (kind, entity_id), mask in keys.items()],
        )
        con.executemany(
            "INSERT INTO scoring_batch_archive_vectors(archive_id,artifact_hash) VALUES(?,?)",
            [(archive_id, artifact_hash) for artifact_hash in sorted(vectors)],
        )
        con.executemany(
            "INSERT INTO scoring_batch_archive_shelf_matches("
            "key_kind,match_key,shelf_provider,candidate_id,archive_id,mask) "
            "VALUES(?,?,?,?,?,?)",
            [(*match, archive_id, mask) for match, mask in shelf.items()],
        )
    _delete_archived_live_rows(stop_check)
    return len(group)


def _member_parts(member, segment: bytes) -> tuple[bytes, dict[str, list]]:
    """Split a verified segment into the original payload JSON and its links."""

    if hashlib.sha256(segment).hexdigest() != member["segment_sha256"]:
        raise ValueError("Scoring batch archive checksum does not match")
    raw_bytes = member["payload_bytes"] if member["capture_status"] == "complete" else 0
    return segment[:raw_bytes], json.loads(segment[raw_bytes:])


def _expand(connection, archive_id: int, batch_ids: set[str]) -> Iterator[tuple[Any, bytes, dict]]:
    """Yield (member row, payload JSON, links) for the wanted members of an archive."""

    members = connection.execute(
        f"SELECT batch_id,segment_offset,segment_bytes,segment_sha256,{_BATCH_COLUMNS} "
        "FROM scoring_batch_archived WHERE archive_id=? ORDER BY segment_offset",
        (archive_id,),
    ).fetchall()
    compressed = connection.execute(
        "SELECT compressed FROM scoring_batch_archives WHERE id=?", (archive_id,)
    ).fetchone()[0]
    remaining = batch_ids & {member["batch_id"] for member in members}
    segments = _segments(compressed, [member["segment_bytes"] for member in members])
    for member, segment in zip(members, segments):
        if member["batch_id"] in remaining:
            remaining.discard(member["batch_id"])
            yield member, *_member_parts(member, segment)
        if not remaining:
            return


def load_archived_batch(connection, batch_id: str) -> tuple[dict[str, Any], dict[str, list]] | None:
    """Return the original batch row, with its payload, and its links."""

    if not has_archive_tables(connection):
        return None
    found = connection.execute(
        "SELECT archive_id FROM scoring_batch_archived WHERE batch_id=?", (batch_id,)
    ).fetchone()
    if found is None:
        return None
    for member, raw, links in _expand(connection, found[0], {batch_id}):
        row = {key: member[key] for key in _BATCH_COLUMNS.split(",")}
        row["payload"] = evidence_archive.pack_zlib_payload(raw)[0] if raw else None
        return row, links
    return None


def archived_batch_ids(connection, kind: str, entity_ids: Sequence[int]) -> set[str]:
    """Archived batches whose links include any of these candidates or reads."""

    found: set[str] = set()
    if not has_archive_tables(connection):
        return found
    for start in range(0, len(entity_ids), 400):
        chunk = entity_ids[start : start + 400]
        marks = ",".join("?" for _ in chunk)
        found.update(
            row[0]
            for row in connection.execute(
                "SELECT m.batch_id FROM scoring_batch_archive_keys k "
                "JOIN scoring_batch_archived m ON m.archive_id=k.archive_id "
                f"AND (k.mask >> m.position) & 1 WHERE k.kind=? AND k.entity_id IN ({marks})",
                (kind, *chunk),
            )
        )
    return found


def all_archived_batch_ids(connection) -> set[str]:
    if not has_archive_tables(connection):
        return set()
    return {row[0] for row in connection.execute("SELECT batch_id FROM scoring_batch_archived")}


def _restore(connection, member, raw: bytes, links: dict[str, list]) -> None:
    batch_id = member["batch_id"]
    columns = _BATCH_COLUMNS.split(",")
    values = [member[column] for column in columns]
    payload = evidence_archive.pack_zlib_payload(raw)[0] if raw else None
    connection.execute(
        f"INSERT INTO scoring_batches(id,payload,{_BATCH_COLUMNS}) "
        f"VALUES({','.join('?' for _ in range(len(columns) + 2))})",
        (batch_id, payload, *values),
    )
    for table, fields, rows in (
        ("scoring_batch_candidates", "candidate_id,score,identity_hash,input_content_hash", "candidates"),
        ("scoring_batch_reads", "read_id", "reads"),
        ("scoring_batch_vectors", "entity_type,entity_id,artifact_hash", "vectors"),
        ("scoring_batch_shelf_matches", "key_kind,match_key,shelf_provider,candidate_id", "shelf"),
    ):
        marks = ",".join("?" for _ in range(fields.count(",") + 2))
        connection.executemany(
            f"INSERT INTO {table}(batch_id,{fields}) VALUES({marks})",
            [(batch_id, *item) for item in links[rows]],
        )


def remove_archived_batches(connection, batch_ids: Iterable[str]) -> set[str]:
    """Erase these batches from their archives and return those that were there.

    An archive cannot be edited in place, so its other batches go back to live
    rows and a later maintenance pass compresses them again.
    """

    wanted = sorted(set(batch_ids))
    if not wanted or not has_archive_tables(connection):
        return set()
    archives: dict[int, set[str]] = {}
    for start in range(0, len(wanted), 400):
        chunk = wanted[start : start + 400]
        marks = ",".join("?" for _ in chunk)
        for row in connection.execute(
            f"SELECT archive_id,batch_id FROM scoring_batch_archived WHERE batch_id IN ({marks})",
            chunk,
        ):
            archives.setdefault(row[0], set()).add(row[1])
    for archive_id, erased in archives.items():
        survivors = {
            row[0]
            for row in connection.execute(
                "SELECT batch_id FROM scoring_batch_archived WHERE archive_id=?", (archive_id,)
            )
        } - erased
        # A batch still awaiting its delete is live already.
        survivors = {
            batch_id
            for batch_id in survivors
            if connection.execute(
                "SELECT 1 FROM scoring_batches WHERE id=?", (batch_id,)
            ).fetchone()
            is None
        }
        if survivors:
            try:
                for member, raw, links in _expand(connection, archive_id, survivors):
                    _restore(connection, member, raw, links)
            except (ValueError, lzma.LZMAError):
                # Erasure must still succeed, and these batches are unreadable anyway.
                LOGGER.warning(
                    "Scoring batch archive %s is damaged; its unreadable batches were dropped",
                    archive_id,
                )
        connection.execute("DELETE FROM scoring_batch_archives WHERE id=?", (archive_id,))
    return set().union(*archives.values()) if archives else set()


def delete_oldest_unreferenced_archive(connection, *, not_newer_than: str | None = None) -> int:
    """Drop the oldest archive nothing references; return how many batches it held."""

    if not has_archive_tables(connection):
        return 0
    row = connection.execute(
        "SELECT a.id,(SELECT COUNT(*) FROM scoring_batch_archived m WHERE m.archive_id=a.id) "
        f"FROM scoring_batch_archives a WHERE {UNREFERENCED_ARCHIVE_SQL} "
        "AND (? IS NULL OR a.newest_captured_at<=?) "
        "ORDER BY a.newest_captured_at,a.id LIMIT 1",
        (not_newer_than, not_newer_than),
    ).fetchone()
    if row is None:
        return 0
    connection.execute("DELETE FROM scoring_batch_archives WHERE id=?", (row[0],))
    return row[1]
