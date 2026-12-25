"""Shared procedural codec, vector, quota, and replay helpers for evidence archives."""

from __future__ import annotations

import hashlib
import json
import math
import re
import threading
import time
import weakref
import zlib
from collections.abc import Callable, Iterable, Mapping
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any

import numpy as np

from .identity import book_identity


MAX_FIELD_BYTES = 24 * 1024
MAX_JSON_DEPTH = 8
MAX_VECTOR_DIMENSIONS = 8_192
SUPPORTED_ARCHIVE_SCHEMA_VERSIONS = frozenset({1, 2})
WORKER_YIELD_SECONDS = 0.0002
_VECTOR_HASH_QUERY_CHUNK_SIZE = 400


def worker_yield() -> None:
    if threading.current_thread() is not threading.main_thread():
        time.sleep(WORKER_YIELD_SECONDS)

_ALLOWED_VECTOR_LINK_TABLES: dict[tuple[str, str], tuple[str, str]] = {
    ("recommendation_run_evidence_vectors", "run_id"): (
        "INSERT INTO recommendation_run_evidence_vectors("
        "run_id,entity_type,entity_id,artifact_hash) VALUES(?,?,?,?)",
        "SELECT r.entity_type,r.entity_id,r.artifact_hash,"
        "v.backend,v.model,v.dimensions,v.encoding,v.vector "
        "FROM recommendation_run_evidence_vectors r "
        "JOIN recommendation_evidence_vectors v ON v.artifact_hash=r.artifact_hash "
        "WHERE r.run_id=? AND r.artifact_hash IN ({marks})",
    ),
    ("scoring_batch_vectors", "batch_id"): (
        "INSERT INTO scoring_batch_vectors("
        "batch_id,entity_type,entity_id,artifact_hash) VALUES(?,?,?,?)",
        "SELECT r.entity_type,r.entity_id,r.artifact_hash,"
        "v.backend,v.model,v.dimensions,v.encoding,v.vector "
        "FROM scoring_batch_vectors r "
        "JOIN recommendation_evidence_vectors v ON v.artifact_hash=r.artifact_hash "
        "WHERE r.batch_id=? AND r.artifact_hash IN ({marks})",
    ),
}


class EvidenceLimitError(ValueError):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def utc_now() -> str:
    return datetime.now(UTC).isoformat()


class RawJsonState:
    __slots__ = ("dirty", "_root_ref", "raw_json")

    def __init__(self) -> None:
        self.dirty = False
        self._root_ref: tuple[bool, Any] | None = None
        self.raw_json: bytes | None = None

    @property
    def root(self) -> Any:
        if self._root_ref is None:
            return None
        is_weak, target = self._root_ref
        return target() if is_weak else target

    @root.setter
    def root(self, value: Any) -> None:
        if value is None:
            self._root_ref = None
            return
        try:
            self._root_ref = (True, weakref.ref(value))
        except TypeError:
            self._root_ref = (False, value)


class TrackedDict(dict[str, Any]):
    __slots__ = ("_state", "__weakref__")

    def __init__(self, *args: Any, state: RawJsonState, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._state = state

    def __setitem__(self, key: str, value: Any) -> None:
        self._state.dirty = True
        super().__setitem__(key, value)

    def __delitem__(self, key: str) -> None:
        self._state.dirty = True
        super().__delitem__(key)

    def pop(self, *args: Any) -> Any:
        self._state.dirty = True
        return super().pop(*args)

    def popitem(self) -> tuple[str, Any]:
        self._state.dirty = True
        return super().popitem()

    def clear(self) -> None:
        self._state.dirty = True
        super().clear()

    def update(self, *args: Any, **kwargs: Any) -> None:
        self._state.dirty = True
        super().update(*args, **kwargs)

    def setdefault(self, *args: Any) -> Any:
        self._state.dirty = True
        return super().setdefault(*args)

    def __ior__(self, other: Any) -> "TrackedDict":
        self._state.dirty = True
        return super().__ior__(other)  # type: ignore[return-value]


class TrackedList(list[Any]):
    __slots__ = ("_state", "__weakref__")

    def __init__(self, iterable: Iterable[Any] = (), *, state: RawJsonState) -> None:
        super().__init__(iterable)
        self._state = state

    def __setitem__(self, index: Any, value: Any) -> None:
        self._state.dirty = True
        super().__setitem__(index, value)

    def __delitem__(self, index: Any) -> None:
        self._state.dirty = True
        super().__delitem__(index)

    def append(self, value: Any) -> None:
        self._state.dirty = True
        super().append(value)

    def extend(self, values: Iterable[Any]) -> None:
        self._state.dirty = True
        super().extend(values)

    def insert(self, index: int, value: Any) -> None:
        self._state.dirty = True
        super().insert(index, value)

    def pop(self, *args: Any) -> Any:
        self._state.dirty = True
        return super().pop(*args)

    def remove(self, value: Any) -> None:
        self._state.dirty = True
        super().remove(value)

    def clear(self) -> None:
        self._state.dirty = True
        super().clear()

    def sort(self, *args: Any, **kwargs: Any) -> None:
        self._state.dirty = True
        super().sort(*args, **kwargs)

    def reverse(self) -> None:
        self._state.dirty = True
        super().reverse()

    def __iadd__(self, values: Iterable[Any]) -> "TrackedList":
        self._state.dirty = True
        return super().__iadd__(values)

    def __imul__(self, count: Any) -> "TrackedList":
        self._state.dirty = True
        return super().__imul__(count)


def wrap_tracked(value: Any, state: RawJsonState) -> Any:
    if isinstance(value, TrackedDict) and value._state is state:
        return value
    if isinstance(value, TrackedList) and value._state is state:
        return value
    if isinstance(value, dict):
        return TrackedDict(
            ((k, wrap_tracked(v, state)) for k, v in value.items()),
            state=state,
        )
    if isinstance(value, list):
        return TrackedList(
            (wrap_tracked(item, state) for item in value),
            state=state,
        )
    return value


def json_value(
    value: Any,
    *,
    depth: int = 0,
    state: RawJsonState | None = None,
) -> Any:
    if depth > MAX_JSON_DEPTH:
        raise EvidenceLimitError("json_depth_exceeded")
    if isinstance(value, np.generic):
        value = value.item()
    if value is None or isinstance(value, (str, bool, int)):
        if isinstance(value, str) and len(value.encode("utf-8")) > MAX_FIELD_BYTES:
            raise EvidenceLimitError("field_limit_exceeded")
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise EvidenceLimitError("non_finite_value")
        return value
    if isinstance(value, (list, tuple)):
        if len(value) > 1_000:
            raise EvidenceLimitError("field_item_limit_exceeded")
        items_gen = (json_value(item, depth=depth + 1, state=state) for item in value)
        return TrackedList(items_gen, state=state) if state is not None else list(items_gen)
    if isinstance(value, Mapping):
        if len(value) > 128:
            raise EvidenceLimitError("field_item_limit_exceeded")
        pairs: list[tuple[str, Any]] = []
        for key, item in value.items():
            if not isinstance(key, str) or len(key) > 128:
                raise EvidenceLimitError("invalid_json_key")
            pairs.append((key, json_value(item, depth=depth + 1, state=state)))
        return TrackedDict(pairs, state=state) if state is not None else dict(pairs)
    raise EvidenceLimitError("unsupported_json_value")


def canonical_json(value: Any) -> bytes:
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeError) as exc:
        raise EvidenceLimitError("serialization_failed") from exc


def safe_identifier(value: Any, *, fallback: str = "unknown") -> str:
    if not isinstance(value, str):
        return fallback
    candidate = value.strip()
    if (
        not candidate
        or len(candidate) > 128
        or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/+-]*", candidate)
        or "://" in candidate
    ):
        return fallback
    return candidate


def identity_hash(title: Any, author: Any) -> str:
    identity = book_identity(str(title or ""), str(author or ""))
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()


def bounded_materialize(
    values: Iterable[Any],
    *,
    limit: int,
    reason: str,
    error_cls: type[Exception] = EvidenceLimitError,
) -> list[Any]:
    result = []
    for value in values:
        if len(result) >= limit:
            raise error_cls(reason)
        result.append(value)
    return result


def snapshot_record(
    item: Mapping[str, Any],
    fields: Iterable[str],
    *,
    error_cls: type[Exception] = EvidenceLimitError,
    invalid_reason: str = "invalid_record",
    state: RawJsonState | None = None,
) -> dict[str, Any]:
    if not isinstance(item, Mapping):
        raise error_cls(invalid_reason)
    pairs = (
        (field, json_value(item[field], state=state))
        for field in fields
        if field in item
    )
    return TrackedDict(pairs, state=state) if state is not None else dict(pairs)


@lru_cache(maxsize=64)
def vector_artifact_spec_bytes(
    *,
    backend: str,
    model: str,
    dimensions: int,
    encoding: str = "float32-le",
) -> bytes:
    try:
        return json.dumps(
            {
                "backend": backend,
                "model": model,
                "dimensions": dimensions,
                "encoding": encoding,
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeError) as exc:
        raise EvidenceLimitError("serialization_failed") from exc


def compute_vector_digests(
    *,
    backend: str,
    model: str,
    dimensions: int,
    raw: bytes,
    encoding: str = "float32-le",
) -> tuple[str, str]:
    spec = vector_artifact_spec_bytes(
        backend=backend,
        model=model,
        dimensions=dimensions,
        encoding=encoding,
    )
    artifact_hash = hashlib.sha256(spec + b"\0" + raw).hexdigest()
    vector_sha256 = hashlib.sha256(raw).hexdigest()
    return artifact_hash, vector_sha256


def encode_float32_vector(
    vector: Any,
    *,
    max_dimensions: int = MAX_VECTOR_DIMENSIONS,
    error_cls: type[Exception] = EvidenceLimitError,
) -> tuple[bytes, int]:
    try:
        values = np.asarray(vector, dtype=np.float32)
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise error_cls("invalid_vector") from exc
    if (
        values.ndim != 1
        or not values.size
        or values.size > max_dimensions
        or not np.isfinite(values).all()
    ):
        raise error_cls("invalid_vector")
    raw = values.astype(np.dtype("<f4"), copy=False).tobytes(order="C")
    return raw, int(values.size)


def query_embedding_cache_rows(
    connection,
    *,
    backend: str,
    model: str,
    entities: Iterable[tuple[str, int]],
    batch_size: int = 400,
) -> dict[tuple[str, int], tuple[str, int]]:
    grouped: dict[str, list[int]] = {"read": [], "candidate": []}
    for kind, entity_id in entities:
        cache_kind = "candidate" if kind == "interaction" else kind
        if cache_kind in grouped:
            grouped[cache_kind].append(int(entity_id))
    step = max(1, int(batch_size))
    found: dict[tuple[str, int], tuple[str, int]] = {}
    for cache_kind in ("read", "candidate"):
        entity_ids = grouped[cache_kind]
        for start in range(0, len(entity_ids), step):
            batch = entity_ids[start : start + step]
            if not batch:
                continue
            marks = ",".join("?" for _ in batch)
            rows = connection.execute(
                "SELECT entity_id,content_hash,dimensions FROM embeddings "
                "WHERE entity_type=? AND backend=? AND model=? "
                f"AND entity_id IN ({marks})",
                (cache_kind, backend, model, *batch),
            ).fetchall()
            for row in rows:
                found[(cache_kind, int(row["entity_id"]))] = (
                    str(row["content_hash"] or ""),
                    int(row["dimensions"] or 0),
                )
    return found


def _copy_vector_provenance(
    descriptor: dict[str, Any], artifact: Mapping[str, Any]
) -> None:
    source_hash_status = artifact.get("source_hash_status")
    if source_hash_status in {"cache_mismatch", "cache_row_missing"}:
        descriptor["source_hash_status"] = source_hash_status
        if source_hash_status == "cache_mismatch":
            stored_hash = artifact.get("stored_cache_content_hash")
            descriptor["stored_cache_content_hash"] = (
                stored_hash if isinstance(stored_hash, str) else ""
            )

    dimension_status = artifact.get("dimension_status")
    if dimension_status in {"cache_mismatch", "cache_row_missing"}:
        descriptor["dimension_status"] = dimension_status
        if dimension_status == "cache_mismatch":
            try:
                stored_dimensions = int(artifact.get("stored_cache_dimensions") or 0)
            except (TypeError, ValueError, OverflowError):
                stored_dimensions = 0
            descriptor["stored_cache_dimensions"] = stored_dimensions


def build_vector_artifacts(
    connection,
    *,
    backend: str,
    model: str,
    specs: Iterable[tuple[str, int, Any, str]],
    max_vectors: int,
    max_vector_bytes: int,
    max_dimensions: int = MAX_VECTOR_DIMENSIONS,
    batch_size: int = 400,
    include_digests: bool = True,
    cache_rows: Mapping[tuple[str, int], tuple[str, int]] | None = None,
    state: RawJsonState | None = None,
    error_cls: type[Exception] = EvidenceLimitError,
    progress: dict[str, int] | None = None,
) -> tuple[list[dict[str, Any]], int]:
    spec_list = list(specs)
    if len(spec_list) > max_vectors:
        raise error_cls("vector_count_exceeded")
    resolved_cache_rows = (
        cache_rows
        if cache_rows is not None
        else query_embedding_cache_rows(
            connection,
            backend=backend,
            model=model,
            entities=[(entity_type, int(entity_id)) for entity_type, entity_id, _, _ in spec_list],
            batch_size=batch_size,
        )
    )
    artifacts: list[dict[str, Any]] = []
    vector_bytes_total = 0
    seen_keys: set[tuple[str, int]] = set()
    for entity_type, raw_entity_id, vector, source_hash in spec_list:
        entity_id = int(raw_entity_id)
        key = (entity_type, entity_id)
        if key in seen_keys:
            raise error_cls("duplicate_vector_identity")
        seen_keys.add(key)
        raw, dimensions = encode_float32_vector(
            vector,
            max_dimensions=max_dimensions,
            error_cls=error_cls,
        )
        vector_bytes_total += len(raw)
        if progress is not None:
            progress["vector_count"] = int(progress.get("vector_count", 0)) + 1
        if vector_bytes_total > max_vector_bytes:
            raise error_cls("vector_bytes_exceeded")
        cache_kind = "candidate" if entity_type == "interaction" else entity_type
        stored_hash, stored_dimensions = resolved_cache_rows.get(
            (cache_kind, entity_id), ("", 0)
        )
        pairs: list[tuple[str, Any]] = [
            ("entity_type", entity_type),
            ("entity_id", entity_id),
            ("backend", backend),
            ("model", model),
            ("dimensions", dimensions),
            ("encoding", "float32-le"),
            ("source_content_hash", source_hash),
            ("stored_cache_content_hash", stored_hash),
            (
                "source_hash_status",
                "cache_match"
                if stored_hash and stored_hash == source_hash
                else "cache_mismatch"
                if stored_hash
                else "cache_row_missing",
            ),
            ("stored_cache_dimensions", stored_dimensions),
        ]
        if include_digests:
            artifact_hash, vector_sha256 = compute_vector_digests(
                backend=backend,
                model=model,
                dimensions=dimensions,
                raw=raw,
            )
            pairs.append(("artifact_hash", artifact_hash))
            pairs.append(("vector_sha256", vector_sha256))
        pairs.append(
            (
                "dimension_status",
                "cache_match"
                if stored_dimensions == dimensions
                else "cache_mismatch"
                if stored_dimensions
                else "cache_row_missing",
            )
        )
        pairs.append(("vector_bytes", raw))
        artifacts.append(
            TrackedDict(pairs, state=state) if state is not None else dict(pairs)
        )
    return (
        TrackedList(artifacts, state=state) if state is not None else artifacts,
        vector_bytes_total,
    )


def strip_vector_manifest(
    artifacts: Iterable[Mapping[str, Any]],
    *,
    state: RawJsonState | None = None,
) -> list[dict[str, Any]]:
    manifest_keys = (
        "entity_type",
        "entity_id",
        "backend",
        "model",
        "dimensions",
        "encoding",
        "source_content_hash",
        "artifact_hash",
        "vector_sha256",
    )
    items = []
    for item in artifacts:
        descriptor = {key: item[key] for key in manifest_keys if key in item}
        _copy_vector_provenance(descriptor, item)
        items.append(
            TrackedDict(descriptor, state=state) if state is not None else descriptor
        )
    return TrackedList(items, state=state) if state is not None else items


def pack_zlib_payload(raw_json: bytes) -> tuple[bytes, str]:
    return zlib.compress(raw_json, level=1), hashlib.sha256(raw_json).hexdigest()


def validate_vector_artifacts(
    artifacts: Iterable[Any],
    *,
    allowed_entity_types: Iterable[str],
    max_dimensions: int = MAX_VECTOR_DIMENSIONS,
    verify_checksums: bool = False,
    trust_precomputed_digests: bool = False,
    non_mapping_reason: str | None = "invalid_vector_manifest",
    error_cls: type[Exception] = EvidenceLimitError,
) -> tuple[list[tuple[dict[str, Any], bytes, str]], list[dict[str, Any]], dict[str, int]]:
    allowed_types = set(allowed_entity_types)
    vector_records: list[tuple[dict[str, Any], bytes, str]] = []
    manifest: list[dict[str, Any]] = []
    unique_vector_bytes: dict[str, int] = {}
    for artifact in artifacts:
        if not isinstance(artifact, Mapping):
            if non_mapping_reason is None:
                raise TypeError("Vector artifact must be a mapping")
            raise error_cls(non_mapping_reason)
        raw = artifact.get("vector_bytes")
        if not isinstance(raw, bytes) or not raw or len(raw) % 4:
            raise error_cls("invalid_vector_artifact")
        dimensions = int(artifact.get("dimensions") or 0)
        if (
            dimensions <= 0
            or dimensions > max_dimensions
            or len(raw) != dimensions * 4
            or artifact.get("encoding") != "float32-le"
        ):
            raise error_cls("invalid_vector_artifact")
        backend = safe_identifier(artifact.get("backend"))
        model = safe_identifier(artifact.get("model"))
        entity_type = artifact.get("entity_type")
        if not isinstance(entity_type, str) or entity_type not in allowed_types:
            raise error_cls("invalid_vector_artifact")
        entity_id = int(artifact.get("entity_id") or 0)
        if entity_id <= 0:
            raise error_cls("invalid_vector_artifact")
        if (
            trust_precomputed_digests
            and not verify_checksums
            and isinstance(artifact.get("artifact_hash"), str)
            and isinstance(artifact.get("vector_sha256"), str)
        ):
            artifact_hash = artifact["artifact_hash"]
            vector_sha256 = artifact["vector_sha256"]
        else:
            artifact_hash, vector_sha256 = compute_vector_digests(
                backend=backend,
                model=model,
                dimensions=dimensions,
                raw=raw,
            )
            if verify_checksums and (
                artifact.get("artifact_hash") != artifact_hash
                or artifact.get("vector_sha256") != vector_sha256
            ):
                raise error_cls("invalid_vector_checksum")
            if (
                artifact.get("artifact_hash") is not None
                and artifact.get("artifact_hash") != artifact_hash
            ) or (
                artifact.get("vector_sha256") is not None
                and artifact.get("vector_sha256") != vector_sha256
            ):
                raise error_cls("invalid_vector_checksum")
        descriptor = {
            "entity_type": entity_type,
            "entity_id": entity_id,
            "backend": backend,
            "model": model,
            "dimensions": dimensions,
            "encoding": "float32-le",
            "source_content_hash": str(artifact.get("source_content_hash") or ""),
            "artifact_hash": artifact_hash,
            "vector_sha256": vector_sha256,
        }
        _copy_vector_provenance(descriptor, artifact)
        unique_vector_bytes.setdefault(artifact_hash, len(raw))
        vector_records.append((descriptor, raw, artifact_hash))
        manifest.append(descriptor)
    return vector_records, manifest, unique_vector_bytes


def archive_used_bytes(connection) -> int:
    row = connection.execute(
        "SELECT used_bytes FROM recommendation_evidence_budget WHERE id=1"
    ).fetchone()
    return int(row["used_bytes"] if row else 0)


def enforce_archive_quota(
    connection,
    *,
    unique_vector_bytes: Mapping[str, int],
    non_vector_bytes: int,
    max_bytes: int,
    rotate_fn: Callable[..., Any],
    used_bytes_fn: Callable[[Any], int] = archive_used_bytes,
    exclude_run_ids: Iterable[str] = (),
    error_cls: type[Exception] = EvidenceLimitError,
) -> int:
    rotation = rotate_fn(
        connection,
        incoming_bytes=int(non_vector_bytes) + sum(unique_vector_bytes.values()),
        max_bytes=max_bytes,
        exclude_run_ids=exclude_run_ids,
    )
    existing_hashes: set[str] = set()
    ordered_hashes = list(unique_vector_bytes)
    for start in range(0, len(ordered_hashes), _VECTOR_HASH_QUERY_CHUNK_SIZE):
        batch_hashes = ordered_hashes[start : start + _VECTOR_HASH_QUERY_CHUNK_SIZE]
        marks = ",".join("?" for _ in batch_hashes)
        existing_hashes.update(
            str(row["artifact_hash"])
            for row in connection.execute(
                f"SELECT artifact_hash FROM recommendation_evidence_vectors WHERE artifact_hash IN ({marks})",
                batch_hashes,
            ).fetchall()
        )
    new_vector_bytes = sum(
        int(byte_len)
        for artifact_hash, byte_len in unique_vector_bytes.items()
        if artifact_hash not in existing_hashes
    )
    if isinstance(rotation, Mapping) and rotation.get("used_bytes_after") is not None:
        used_bytes = int(rotation["used_bytes_after"])
    else:
        used_bytes = int(used_bytes_fn(connection))
    if used_bytes + int(non_vector_bytes) + new_vector_bytes > int(max_bytes):
        raise error_cls("storage_quota_exceeded")
    return new_vector_bytes


def persist_vector_artifacts(
    connection,
    *,
    owner_id: str,
    vector_records: Iterable[tuple[Mapping[str, Any], bytes, str]],
    link_table: str,
    owner_column: str,
    collision_label: str,
) -> None:
    insert_link_sql, _ = _ALLOWED_VECTOR_LINK_TABLES[(link_table, owner_column)]
    unique_vectors: dict[str, tuple[Mapping[str, Any], bytes]] = {}
    link_rows: list[tuple[str, Any, Any, str]] = []
    for descriptor, raw, artifact_hash in vector_records:
        existing_entry = unique_vectors.get(artifact_hash)
        if existing_entry is not None:
            if existing_entry[1] != raw:
                raise ValueError(f"{collision_label} vector artifact hash collision")
        else:
            unique_vectors[artifact_hash] = (descriptor, raw)
        link_rows.append(
            (
                owner_id,
                descriptor["entity_type"],
                descriptor["entity_id"],
                artifact_hash,
            )
        )
    if not link_rows:
        return

    ordered_hashes = list(unique_vectors)
    existing_hashes: set[str] = set()
    for start in range(0, len(ordered_hashes), _VECTOR_HASH_QUERY_CHUNK_SIZE):
        batch_hashes = ordered_hashes[start : start + _VECTOR_HASH_QUERY_CHUNK_SIZE]
        marks = ",".join("?" for _ in batch_hashes)
        for row in connection.execute(
            "SELECT artifact_hash, vector FROM recommendation_evidence_vectors "
            f"WHERE artifact_hash IN ({marks})",
            batch_hashes,
        ).fetchall():
            stored_hash = str(row["artifact_hash"])
            if bytes(row["vector"]) != unique_vectors[stored_hash][1]:
                raise ValueError(f"{collision_label} vector artifact hash collision")
            existing_hashes.add(stored_hash)

    missing_hashes = [
        artifact_hash
        for artifact_hash in ordered_hashes
        if artifact_hash not in existing_hashes
    ]
    if missing_hashes:
        missing_rows = [
            (
                artifact_hash,
                unique_vectors[artifact_hash][0]["backend"],
                unique_vectors[artifact_hash][0]["model"],
                unique_vectors[artifact_hash][0]["dimensions"],
                "float32-le",
                unique_vectors[artifact_hash][1],
            )
            for artifact_hash in missing_hashes
        ]
        cursor = connection.executemany(
            "INSERT OR IGNORE INTO recommendation_evidence_vectors("
            "artifact_hash,backend,model,dimensions,encoding,vector) "
            "VALUES(?,?,?,?,?,?)",
            missing_rows,
        )
        if cursor is None or cursor.rowcount != len(missing_rows):
            verified_missing: set[str] = set()
            for start in range(0, len(missing_hashes), _VECTOR_HASH_QUERY_CHUNK_SIZE):
                batch_hashes = missing_hashes[
                    start : start + _VECTOR_HASH_QUERY_CHUNK_SIZE
                ]
                marks = ",".join("?" for _ in batch_hashes)
                for row in connection.execute(
                    "SELECT artifact_hash, vector FROM recommendation_evidence_vectors "
                    f"WHERE artifact_hash IN ({marks})",
                    batch_hashes,
                ).fetchall():
                    stored_hash = str(row["artifact_hash"])
                    if bytes(row["vector"]) != unique_vectors[stored_hash][1]:
                        raise ValueError(
                            f"{collision_label} vector artifact hash collision"
                        )
                    verified_missing.add(stored_hash)
            if len(verified_missing) != len(missing_hashes):
                raise ValueError(f"{collision_label} vector artifact hash collision")

    connection.executemany(insert_link_sql, link_rows)


def _capitalize_label(label: str) -> str:
    return label[:1].upper() + label[1:] if label else label


def unpack_verified_zlib_json(
    row: Mapping[str, Any],
    *,
    supported_schemas: Iterable[int] = SUPPORTED_ARCHIVE_SCHEMA_VERSIONS,
    artifact_label: str,
) -> tuple[int, dict[str, Any]]:
    label_cap = _capitalize_label(artifact_label)
    if row["payload_encoding"] != "zlib-json" or row["payload"] is None:
        raise ValueError(f"Unsupported {artifact_label} encoding")
    try:
        raw_json = zlib.decompress(bytes(row["payload"]))
        if len(raw_json) != int(row["payload_bytes"]):
            raise ValueError(f"{label_cap} size does not match")
        if hashlib.sha256(raw_json).hexdigest() != str(row["payload_sha256"]):
            raise ValueError(f"{label_cap} checksum does not match")
        payload = json.loads(raw_json)
    except (zlib.error, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"{label_cap} payload is unreadable") from exc
    schema_version = int(row["schema_version"])
    if (
        not isinstance(payload, dict)
        or schema_version not in set(supported_schemas)
        or int(payload.get("schema_version", 0)) != schema_version
    ):
        raise ValueError(f"Unsupported {artifact_label} schema")
    return schema_version, payload


def load_verified_vectors(
    connection,
    *,
    owner_id: str,
    descriptors: Iterable[Any],
    expected_count: int,
    link_table: str,
    owner_column: str,
    artifact_label: str,
    links: Iterable[tuple[str, int, str]] | None = None,
) -> list[dict[str, Any]]:
    """Verify an owner's vectors; `links` replaces its rows in the link table."""

    _, select_linked_batch_sql = _ALLOWED_VECTOR_LINK_TABLES[(link_table, owner_column)]
    label_cap = _capitalize_label(artifact_label)
    parsed_descriptors: list[tuple[dict[str, Any], str, int, str]] = []
    unique_hashes: list[str] = []
    seen_hashes: set[str] = set()
    for descriptor in descriptors:
        if not isinstance(descriptor, dict):
            raise ValueError(f"{label_cap} vector manifest is invalid")
        artifact_hash = str(descriptor.get("artifact_hash") or "")
        entity_type = str(descriptor.get("entity_type") or "")
        entity_id = int(descriptor.get("entity_id") or 0)
        parsed_descriptors.append((descriptor, entity_type, entity_id, artifact_hash))
        if artifact_hash not in seen_hashes:
            seen_hashes.add(artifact_hash)
            unique_hashes.append(artifact_hash)

    linked_rows: dict[tuple[str, int, str], Any] = {}
    if links is not None:
        artifacts: dict[str, Any] = {}
        for start in range(0, len(unique_hashes), _VECTOR_HASH_QUERY_CHUNK_SIZE):
            batch_hashes = unique_hashes[start : start + _VECTOR_HASH_QUERY_CHUNK_SIZE]
            marks = ",".join("?" for _ in batch_hashes)
            for row in connection.execute(
                "SELECT artifact_hash,backend,model,dimensions,encoding,vector "
                f"FROM recommendation_evidence_vectors WHERE artifact_hash IN ({marks})",
                batch_hashes,
            ):
                artifacts[str(row["artifact_hash"])] = row
        for entity_type, entity_id, artifact_hash in links:
            if artifact_hash in artifacts:
                linked_rows[(entity_type, entity_id, artifact_hash)] = artifacts[artifact_hash]
        unique_hashes = []
    for start in range(0, len(unique_hashes), _VECTOR_HASH_QUERY_CHUNK_SIZE):
        batch_hashes = unique_hashes[start : start + _VECTOR_HASH_QUERY_CHUNK_SIZE]
        marks = ",".join("?" for _ in batch_hashes)
        for row in connection.execute(
            select_linked_batch_sql.format(marks=marks),
            (owner_id, *batch_hashes),
        ).fetchall():
            linked_rows[
                (str(row["entity_type"]), int(row["entity_id"]), str(row["artifact_hash"]))
            ] = row

    verified_by_hash: dict[str, tuple[str, str, int, str, bytes, str, str]] = {}
    vectors: list[dict[str, Any]] = []
    for descriptor, entity_type, entity_id, artifact_hash in parsed_descriptors:
        linked = linked_rows.get((entity_type, entity_id, artifact_hash))
        if linked is None:
            raise ValueError(f"{label_cap} vector artifact is missing")
        cached = verified_by_hash.get(artifact_hash)
        if cached is None:
            raw = bytes(linked["vector"])
            dimensions = int(linked["dimensions"])
            backend = str(linked["backend"])
            model = str(linked["model"])
            encoding = str(linked["encoding"])
            expected_artifact_hash, expected_vector_sha256 = compute_vector_digests(
                backend=backend,
                model=model,
                dimensions=dimensions,
                raw=raw,
                encoding=encoding,
            )
            cached = (
                backend,
                model,
                dimensions,
                encoding,
                raw,
                expected_artifact_hash,
                expected_vector_sha256,
            )
            verified_by_hash[artifact_hash] = cached
        else:
            (
                backend,
                model,
                dimensions,
                encoding,
                raw,
                expected_artifact_hash,
                expected_vector_sha256,
            ) = cached
        if (
            encoding != "float32-le"
            or descriptor.get("encoding") != "float32-le"
            or descriptor.get("backend") != backend
            or descriptor.get("model") != model
            or int(descriptor.get("dimensions") or 0) != dimensions
            or len(raw) != dimensions * 4
            or expected_artifact_hash != artifact_hash
            or expected_vector_sha256 != descriptor.get("vector_sha256")
        ):
            raise ValueError(f"{label_cap} vector checksum does not match")
        loaded_hash_status = str(descriptor.get("source_hash_status") or "cache_match")
        loaded_dim_status = str(
            descriptor.get("dimension_status")
            or (
                "cache_row_missing"
                if loaded_hash_status == "cache_row_missing"
                else "cache_match"
            )
        )
        vectors.append(
            {
                "source_hash_status": loaded_hash_status,
                "dimension_status": loaded_dim_status,
                **descriptor,
                "vector_bytes": raw,
            }
        )
    if len(vectors) != int(expected_count):
        raise ValueError(f"{label_cap} vector count does not match")
    return vectors


def read_zlib_json_mapping(
    payload_encoding: Any,
    payload: Any,
) -> Mapping[str, Any] | None:
    if payload_encoding != "zlib-json" or not payload:
        return None
    try:
        decoded = json.loads(zlib.decompress(bytes(payload)))
    except Exception:
        return None
    return decoded if isinstance(decoded, Mapping) else None


def unwrap_replay_decision(
    record_or_decision: Mapping[str, Any],
    *,
    supported_schemas: Iterable[int] = SUPPORTED_ARCHIVE_SCHEMA_VERSIONS,
    artifact_label: str,
    key_by_entity_type: bool,
) -> tuple[Mapping[str, Any], int, dict[Any, np.ndarray]]:
    label_cap = _capitalize_label(artifact_label)
    if not isinstance(record_or_decision, Mapping):
        raise ValueError(f"{label_cap} record must be a mapping")
    if "decision" in record_or_decision and isinstance(
        record_or_decision.get("decision"), Mapping
    ):
        if record_or_decision.get("capture_status") != "complete":
            raise ValueError(f"Incomplete {artifact_label} cannot be replayed")
        decision = record_or_decision["decision"]
    else:
        if record_or_decision.get("capture_status") not in (None, "complete"):
            raise ValueError(f"Incomplete {artifact_label} cannot be replayed")
        decision = record_or_decision

    schema_version = int(decision.get("schema_version") or 0)
    if schema_version not in set(supported_schemas):
        raise ValueError(f"Unsupported {artifact_label} schema")

    vector_sources = decision.get("_vector_artifacts") or decision.get("vectors") or []
    vector_map: dict[Any, np.ndarray] = {}
    for item in vector_sources:
        if not isinstance(item, Mapping) or "vector_bytes" not in item:
            continue
        key: Any = (
            (str(item["entity_type"]), int(item["entity_id"]))
            if key_by_entity_type
            else int(item["entity_id"])
        )
        vector_map[key] = np.frombuffer(bytes(item["vector_bytes"]), dtype="<f4").copy()

    return decision, schema_version, vector_map
