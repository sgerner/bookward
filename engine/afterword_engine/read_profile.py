"""Immutable read-profile preparation separated from vectorized candidate ranking."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import math
import threading
import time
from types import MappingProxyType
from typing import Any

import numpy as np

from .identity import (
    book_identity,
    book_identity_and_author_key,
    book_row_author_identity_keys_readonly,
)
from .read_dates import read_day as _read_day


__all__ = [
    "ReadProfile",
    "empty_read_profile",
    "is_usable_embedding_vector",
    "normalized_vector_matrix",
    "prepare_read_profile",
    "rehydrate_read_profile_rows",
]


def normalized_vector_matrix(
    vectors: Sequence[Sequence[float]], dimensions: int | None = None
) -> np.ndarray:
    """Validate vectors and return row-normalized float32 vectors."""
    if len(vectors) == 0:
        return np.empty((0, dimensions or 0), dtype=np.float32)
    try:
        with np.errstate(over="ignore", invalid="ignore"):
            if (
                isinstance(vectors, np.ndarray)
                or not isinstance(vectors, (list, tuple))
                or len(vectors) <= 128
            ):
                matrix = np.asarray(vectors, dtype=np.float64)
            else:
                chunks = []
                expected_cols: int | None = None
                in_worker = threading.current_thread() is not threading.main_thread()
                for start in range(0, len(vectors), 128):
                    if in_worker and start:
                        time.sleep(0)
                    chunk = np.asarray(vectors[start : start + 128], dtype=np.float64)
                    if chunk.ndim != 2 or not chunk.shape[1]:
                        chunks = []
                        matrix = np.empty((0, 0), dtype=np.float64)
                        break
                    if expected_cols is None:
                        expected_cols = int(chunk.shape[1])
                    elif chunk.shape[1] != expected_cols:
                        raise ValueError("embedding vectors must contain numeric rows")
                    chunks.append(chunk)
                if chunks:
                    matrix = np.vstack(chunks)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("embedding vectors must contain numeric rows") from exc
    if matrix.ndim != 2 or not matrix.shape[1]:
        raise ValueError("embedding vectors must be non-empty, equally sized rows")
    if dimensions is not None and matrix.shape[1] != dimensions:
        raise ValueError("embedding dimensions do not match")
    if not np.isfinite(matrix).all():
        raise ValueError("embedding vectors must contain only finite values")
    # Scale before taking the norm: direct float32 or float64 squaring can
    # overflow for large but finite provider vectors and silently turn them
    # into zero vectors.
    scales = np.max(np.abs(matrix), axis=1, keepdims=True)
    scaled = np.divide(matrix, scales, out=np.zeros_like(matrix), where=scales != 0)
    norms = np.linalg.norm(scaled, axis=1, keepdims=True)
    np.divide(scaled, norms, out=scaled, where=norms != 0)
    return scaled.astype(np.float32)


def _freeze_array(array: np.ndarray) -> np.ndarray:
    array.setflags(write=False)
    return array


@dataclass(frozen=True, slots=True)
class ReadProfile:
    """Immutable precomputed read history matrices, indices, dates, and identities."""

    dimensions: int
    size: int
    rating_sum: float
    all_matrix: np.ndarray
    pos_matrix: np.ndarray
    neg_matrix: np.ndarray
    rating_values: np.ndarray
    read_ordinals: np.ndarray
    positive_history_indices: np.ndarray
    negative_history_indices: np.ndarray
    non_negative_history_indices: np.ndarray
    positive_column_by_history_index: np.ndarray
    negative_column_by_history_index: np.ndarray
    history_identities: tuple[str, ...]
    author_keys: tuple[str, ...]
    history_index_by_identity: Mapping[str, int]
    author_history_indices: Mapping[str, tuple[int, ...]]
    positive_titles: tuple[Any, ...]
    negative_titles: tuple[Any, ...]
    history_rows: tuple[Mapping[str, Any], ...] | None = None
    history_read_ids: tuple[Any, ...] = ()
    contributor_keys: tuple[frozenset[str], ...] = ()
    legacy_author_keys: bool = False

    def __len__(self) -> int:
        return self.size

    def subset(
        self,
        indices: Sequence[int] | np.ndarray,
        *,
        retain_full_rows: bool = False,
    ) -> "ReadProfile":
        """Slice precomputed history state by profile indices without re-normalizing or re-parsing."""
        idx = np.asarray(indices, dtype=np.int64)
        if idx.ndim != 1:
            raise ValueError("subset indices must be one-dimensional")
        if len(idx) == 0:
            return empty_read_profile(
                self.dimensions,
                retain_full_rows=retain_full_rows,
                legacy_author_keys=self.legacy_author_keys,
            )
        if int(idx.min()) < 0 or int(idx.max()) >= self.size:
            raise IndexError("subset index out of range")
        if len(idx) > 1 and not bool(np.all(idx[:-1] < idx[1:])):
            idx = np.unique(idx)
        if (
            len(idx) == self.size
            and int(idx[0]) == 0
            and int(idx[-1]) == self.size - 1
            and (not retain_full_rows or self.history_rows is not None)
        ):
            return self

        idx_list = idx.tolist()
        size = len(idx_list)
        all_matrix = _freeze_array(self.all_matrix[idx])
        rating_values = _freeze_array(self.rating_values[idx])
        rating_sum = float(rating_values.sum())
        read_ordinals = _freeze_array(self.read_ordinals[idx])
        positive_history_indices = _freeze_array(
            np.flatnonzero(rating_values >= 3.5).astype(np.int64, copy=False)
        )
        negative_history_indices = _freeze_array(
            np.flatnonzero((rating_values > 0) & (rating_values <= 2.5)).astype(np.int64, copy=False)
        )
        non_negative_history_indices = _freeze_array(
            np.flatnonzero(rating_values > 2.5).astype(np.int64, copy=False)
        )
        pos_matrix = (
            _freeze_array(all_matrix[positive_history_indices])
            if len(positive_history_indices)
            else _freeze_array(np.empty((0, self.dimensions), dtype=np.float32))
        )
        neg_matrix = (
            _freeze_array(all_matrix[negative_history_indices])
            if len(negative_history_indices)
            else _freeze_array(np.empty((0, self.dimensions), dtype=np.float32))
        )
        pos_col_by_idx = np.full(size, -1, dtype=np.int64)
        if len(positive_history_indices):
            pos_col_by_idx[positive_history_indices] = np.arange(
                len(positive_history_indices), dtype=np.int64
            )
        _freeze_array(pos_col_by_idx)
        neg_col_by_idx = np.full(size, -1, dtype=np.int64)
        if len(negative_history_indices):
            neg_col_by_idx[negative_history_indices] = np.arange(
                len(negative_history_indices), dtype=np.int64
            )
        _freeze_array(neg_col_by_idx)

        identities = tuple(self.history_identities[i] for i in idx_list)
        author_keys = tuple(self.author_keys[i] for i in idx_list)
        history_index_by_identity = MappingProxyType(
            {ident: pos for pos, ident in enumerate(identities)}
        )
        author_buckets: dict[str, list[int]] = {}
        if self.legacy_author_keys:
            contributor_keys = (
                tuple(self.contributor_keys[i] for i in idx_list)
                if self.contributor_keys
                else tuple(frozenset((akey,)) for akey in author_keys)
            )
            for pos, akey in enumerate(author_keys):
                author_buckets.setdefault(akey, []).append(pos)
        else:
            contributor_keys = (
                tuple(self.contributor_keys[i] for i in idx_list)
                if self.contributor_keys
                else tuple(
                    frozenset((akey,)) if akey else frozenset()
                    for akey in author_keys
                )
            )
            for pos, ckeys in enumerate(contributor_keys):
                for ckey in ckeys:
                    author_buckets.setdefault(ckey, []).append(pos)
        author_history_indices = MappingProxyType(
            {akey: tuple(positions) for akey, positions in author_buckets.items()}
        )
        old_pos_col = self.positive_column_by_history_index
        old_neg_col = self.negative_column_by_history_index
        positive_titles = tuple(
            self.positive_titles[int(old_pos_col[idx_list[int(p)]])]
            for p in positive_history_indices.tolist()
        )
        negative_titles = tuple(
            self.negative_titles[int(old_neg_col[idx_list[int(n)]])]
            for n in negative_history_indices.tolist()
        )
        history_rows = (
            tuple(self.history_rows[i] for i in idx_list)
            if retain_full_rows and self.history_rows is not None
            else None
        )
        history_read_ids = (
            tuple(self.history_read_ids[i] for i in idx_list)
            if self.history_read_ids
            else ()
        )
        return ReadProfile(
            dimensions=self.dimensions,
            size=size,
            rating_sum=rating_sum,
            all_matrix=all_matrix,
            pos_matrix=pos_matrix,
            neg_matrix=neg_matrix,
            rating_values=rating_values,
            read_ordinals=read_ordinals,
            positive_history_indices=positive_history_indices,
            negative_history_indices=negative_history_indices,
            non_negative_history_indices=non_negative_history_indices,
            positive_column_by_history_index=pos_col_by_idx,
            negative_column_by_history_index=neg_col_by_idx,
            history_identities=identities,
            author_keys=author_keys,
            history_index_by_identity=history_index_by_identity,
            author_history_indices=author_history_indices,
            positive_titles=positive_titles,
            negative_titles=negative_titles,
            history_rows=history_rows,
            history_read_ids=history_read_ids,
            contributor_keys=contributor_keys,
            legacy_author_keys=self.legacy_author_keys,
        )


def empty_read_profile(
    dimensions: int = 0,
    *,
    retain_full_rows: bool = True,
    legacy_author_keys: bool = False,
) -> ReadProfile:
    """Return an immutable empty ``ReadProfile`` for empty or unrated cohorts."""
    empty_matrix = _freeze_array(np.empty((0, dimensions), dtype=np.float32))
    empty_floats = _freeze_array(np.empty(0, dtype=np.float64))
    empty_ints = _freeze_array(np.empty(0, dtype=np.int64))
    empty_map: Mapping[Any, Any] = MappingProxyType({})
    return ReadProfile(
        dimensions=dimensions,
        size=0,
        rating_sum=0.0,
        all_matrix=empty_matrix,
        pos_matrix=empty_matrix,
        neg_matrix=empty_matrix,
        rating_values=empty_floats,
        read_ordinals=empty_floats,
        positive_history_indices=empty_ints,
        negative_history_indices=empty_ints,
        non_negative_history_indices=empty_ints,
        positive_column_by_history_index=empty_ints,
        negative_column_by_history_index=empty_ints,
        history_identities=(),
        author_keys=(),
        history_index_by_identity=empty_map,
        author_history_indices=empty_map,
        positive_titles=(),
        negative_titles=(),
        history_rows=() if retain_full_rows else None,
        history_read_ids=(),
        contributor_keys=(),
        legacy_author_keys=legacy_author_keys,
    )


def _valid_read_rating(read: Mapping[str, Any]) -> float | None:
    raw = read.get("rating")
    if isinstance(raw, (bool, np.bool_)):
        return None
    try:
        rating_val = float(raw or 0)
    except (TypeError, ValueError):
        return None
    return rating_val if math.isfinite(rating_val) and 0 < rating_val <= 5 else None


def _duplicate_read_sort_key(read: Mapping[str, Any]) -> tuple[int, int, Any]:
    day = _read_day(read.get("read_at"))
    read_id = read.get("id", 0)
    return (
        0 if day is not None else 1,
        -day.toordinal() if day is not None else 0,
        0 if read_id is None else read_id,
    )


def is_usable_embedding_vector(
    vector: object, expected_dimensions: int | None = None
) -> tuple[bool, int]:
    """Check whether ``vector`` is a non-empty, finite 1D numeric vector."""
    if vector is None:
        return False, 0
    try:
        with np.errstate(over="ignore", invalid="ignore"):
            arr = np.asarray(vector, dtype=np.float64)
    except (TypeError, ValueError, OverflowError):
        return False, 0
    if arr.ndim != 1 or arr.size == 0:
        return False, 0
    if expected_dimensions is not None and arr.size != expected_dimensions:
        return False, 0
    if not np.isfinite(arr).all():
        return False, 0
    return True, int(arr.size)


def _resolve_read_inputs(
    reads: Sequence[Mapping[str, Any]],
    read_vectors: Sequence[Sequence[float] | None] | Mapping[int, Sequence[float] | None],
    *,
    skip_missing_vectors: bool,
) -> tuple[Sequence[Mapping[str, Any]], Sequence[Sequence[float]], int | None]:
    if isinstance(read_vectors, Mapping):
        filtered_reads: list[Mapping[str, Any]] = []
        filtered_vectors: list[Sequence[float]] = []
        inferred_dims: int | None = None
        if not skip_missing_vectors:
            for vec in read_vectors.values():
                if vec is not None and len(vec) > 0:
                    inferred_dims = len(vec)
                    break
            for read in reads:
                raw_id = read.get("id")
                if raw_id is None or isinstance(raw_id, bool):
                    raise ValueError("missing read embedding vector")
                vec = read_vectors.get(int(raw_id))
                if vec is None or len(vec) == 0:
                    raise ValueError(f"missing read embedding vector for id={int(raw_id)}")
                filtered_reads.append(read)
                filtered_vectors.append(vec)
            return filtered_reads, filtered_vectors, inferred_dims

        for read in reads:
            raw_id = read.get("id")
            if raw_id is None or isinstance(raw_id, bool):
                continue
            vec = read_vectors.get(int(raw_id))
            usable, dims = is_usable_embedding_vector(vec, inferred_dims)
            if not usable:
                continue
            if inferred_dims is None:
                inferred_dims = dims
            filtered_reads.append(read)
            filtered_vectors.append(vec)  # type: ignore[arg-type]
        if inferred_dims is None:
            for vec in read_vectors.values():
                usable, dims = is_usable_embedding_vector(vec)
                if usable:
                    inferred_dims = dims
                    break
        return filtered_reads, filtered_vectors, inferred_dims

    if len(reads) != len(read_vectors):
        raise ValueError("items and embedding vectors must have equal lengths")
    if not skip_missing_vectors:
        return reads, read_vectors, None  # type: ignore[return-value]

    filtered_reads = []
    filtered_vectors = []
    inferred_dims = None
    for read, vec in zip(reads, read_vectors):
        usable, dims = is_usable_embedding_vector(vec, inferred_dims)
        if not usable:
            continue
        if inferred_dims is None:
            inferred_dims = dims
        filtered_reads.append(read)
        filtered_vectors.append(vec)  # type: ignore[arg-type]
    return filtered_reads, filtered_vectors, inferred_dims


def prepare_read_profile(
    reads: Sequence[Mapping[str, Any]],
    read_vectors: Sequence[Sequence[float] | None] | Mapping[int, Sequence[float] | None],
    *,
    retain_full_rows: bool = True,
    skip_missing_vectors: bool = False,
    legacy_author_keys: bool = False,
) -> ReadProfile:
    """Normalize read vectors, deduplicate identities, and parse read dates once."""
    resolved_reads, resolved_vectors, inferred_dims = _resolve_read_inputs(
        reads, read_vectors, skip_missing_vectors=skip_missing_vectors
    )
    read_matrix = normalized_vector_matrix(resolved_vectors, inferred_dims)
    dimensions = int(read_matrix.shape[1])
    if len(resolved_reads) == 0:
        return empty_read_profile(
            dimensions,
            retain_full_rows=retain_full_rows,
            legacy_author_keys=legacy_author_keys,
        )

    unique: dict[
        str, tuple[tuple[int, int, Any], Any, float, float, str, str, Mapping[str, Any], int]
    ] = {}
    in_worker = threading.current_thread() is not threading.main_thread()
    for row_index, read in enumerate(resolved_reads):
        if in_worker and row_index and row_index % 128 == 0:
            time.sleep(0)
        rating = _valid_read_rating(read)
        if rating is None:
            continue
        title = read.get("title", "")
        author = read.get("author", "")
        identity, author_key = book_identity_and_author_key(title, author)
        day = _read_day(read.get("read_at"))
        read_id = read.get("id", 0)
        id_key = 0 if read_id is None else read_id
        if day is not None:
            ordinal_int = day.toordinal()
            dedup_key = (0, -ordinal_int, id_key)
            ordinal_float = float(ordinal_int)
        else:
            dedup_key = (1, 0, id_key)
            ordinal_float = np.nan
        previous = unique.get(identity)
        if previous is None or dedup_key < previous[0]:
            unique[identity] = (
                dedup_key,
                id_key,
                rating,
                ordinal_float,
                identity,
                author_key,
                read,
                row_index,
            )

    if not unique:
        return empty_read_profile(
            dimensions,
            retain_full_rows=retain_full_rows,
            legacy_author_keys=legacy_author_keys,
        )

    # Ignore unrated/out-of-range values and resolve similarity ties by read id.
    history = sorted(unique.values(), key=lambda entry: entry[1])
    size = len(history)
    matrix_rows = np.fromiter((entry[7] for entry in history), dtype=np.int64, count=size)
    all_matrix = _freeze_array(read_matrix[matrix_rows])
    rating_values = _freeze_array(
        np.fromiter((entry[2] for entry in history), dtype=np.float64, count=size)
    )
    rating_sum = float(rating_values.sum())
    read_ordinals = _freeze_array(
        np.fromiter((entry[3] for entry in history), dtype=np.float64, count=size)
    )
    positive_history_indices = _freeze_array(
        np.flatnonzero(rating_values >= 3.5).astype(np.int64, copy=False)
    )
    negative_history_indices = _freeze_array(
        np.flatnonzero((rating_values > 0) & (rating_values <= 2.5)).astype(np.int64, copy=False)
    )
    non_negative_history_indices = _freeze_array(
        np.flatnonzero(rating_values > 2.5).astype(np.int64, copy=False)
    )
    pos_matrix = (
        _freeze_array(all_matrix[positive_history_indices])
        if len(positive_history_indices)
        else _freeze_array(np.empty((0, dimensions), dtype=np.float32))
    )
    neg_matrix = (
        _freeze_array(all_matrix[negative_history_indices])
        if len(negative_history_indices)
        else _freeze_array(np.empty((0, dimensions), dtype=np.float32))
    )
    pos_col_by_idx = np.full(size, -1, dtype=np.int64)
    if len(positive_history_indices):
        pos_col_by_idx[positive_history_indices] = np.arange(
            len(positive_history_indices), dtype=np.int64
        )
    _freeze_array(pos_col_by_idx)
    neg_col_by_idx = np.full(size, -1, dtype=np.int64)
    if len(negative_history_indices):
        neg_col_by_idx[negative_history_indices] = np.arange(
            len(negative_history_indices), dtype=np.int64
        )
    _freeze_array(neg_col_by_idx)

    identities = tuple(entry[4] for entry in history)
    author_keys = tuple(entry[5] for entry in history)
    history_index_by_identity = MappingProxyType(
        {ident: index for index, ident in enumerate(identities)}
    )
    author_buckets: dict[str, list[int]] = {}
    if legacy_author_keys:
        contributor_keys = tuple(frozenset((akey,)) for akey in author_keys)
        for index, akey in enumerate(author_keys):
            author_buckets.setdefault(akey, []).append(index)
    else:
        contributor_keys_list: list[frozenset[str]] = []
        for index, entry in enumerate(history):
            raw_ckeys = book_row_author_identity_keys_readonly(entry[6])
            ckeys = (
                raw_ckeys
                if isinstance(raw_ckeys, frozenset)
                else frozenset(raw_ckeys)
            )
            contributor_keys_list.append(ckeys)
            for ckey in ckeys:
                author_buckets.setdefault(ckey, []).append(index)
        contributor_keys = tuple(contributor_keys_list)
    author_history_indices = MappingProxyType(
        {akey: tuple(indices) for akey, indices in author_buckets.items()}
    )
    positive_titles = tuple(
        history[int(p)][6].get("title", "a highly rated book")
        for p in positive_history_indices.tolist()
    )
    negative_titles = tuple(
        history[int(n)][6].get("title", "a low-rated book")
        for n in negative_history_indices.tolist()
    )
    history_rows = tuple(entry[6] for entry in history) if retain_full_rows else None
    history_read_ids = tuple(entry[6].get("id") for entry in history)
    return ReadProfile(
        dimensions=dimensions,
        size=size,
        rating_sum=rating_sum,
        all_matrix=all_matrix,
        pos_matrix=pos_matrix,
        neg_matrix=neg_matrix,
        rating_values=rating_values,
        read_ordinals=read_ordinals,
        positive_history_indices=positive_history_indices,
        negative_history_indices=negative_history_indices,
        non_negative_history_indices=non_negative_history_indices,
        positive_column_by_history_index=pos_col_by_idx,
        negative_column_by_history_index=neg_col_by_idx,
        history_identities=identities,
        author_keys=author_keys,
        history_index_by_identity=history_index_by_identity,
        author_history_indices=author_history_indices,
        positive_titles=positive_titles,
        negative_titles=negative_titles,
        history_rows=history_rows,
        history_read_ids=history_read_ids,
        contributor_keys=contributor_keys,
        legacy_author_keys=legacy_author_keys,
    )


def rehydrate_read_profile_rows(
    profile: ReadProfile, reads: Sequence[Mapping[str, Any]]
) -> ReadProfile:
    """Attach canonical deduplicated read rows onto a slim ``ReadProfile``."""
    by_id_and_identity: dict[tuple[Any, str], Mapping[str, Any]] = {}
    unique: dict[str, tuple[tuple[int, int, Any], Mapping[str, Any]]] = {}
    for read in reads:
        if _valid_read_rating(read) is None:
            continue
        identity = book_identity(read.get("title", ""), read.get("author", ""))
        if identity not in profile.history_index_by_identity:
            continue
        read_id = read.get("id")
        if read_id is not None:
            by_id_and_identity[(read_id, identity)] = read
        dedup_key = _duplicate_read_sort_key(read)
        previous = unique.get(identity)
        if previous is None or dedup_key < previous[0]:
            unique[identity] = (dedup_key, read)
    if len(unique) != profile.size:
        raise ValueError("reads do not match read_profile identities")
    rows_list: list[Mapping[str, Any]] = []
    for pos, ident in enumerate(profile.history_identities):
        expected_id = (
            profile.history_read_ids[pos]
            if pos < len(profile.history_read_ids)
            else None
        )
        if expected_id is not None and (expected_id, ident) in by_id_and_identity:
            rows_list.append(by_id_and_identity[(expected_id, ident)])
        else:
            rows_list.append(unique[ident][1])
    rows = tuple(rows_list)
    return ReadProfile(
        dimensions=profile.dimensions,
        size=profile.size,
        rating_sum=profile.rating_sum,
        all_matrix=profile.all_matrix,
        pos_matrix=profile.pos_matrix,
        neg_matrix=profile.neg_matrix,
        rating_values=profile.rating_values,
        read_ordinals=profile.read_ordinals,
        positive_history_indices=profile.positive_history_indices,
        negative_history_indices=profile.negative_history_indices,
        non_negative_history_indices=profile.non_negative_history_indices,
        positive_column_by_history_index=profile.positive_column_by_history_index,
        negative_column_by_history_index=profile.negative_column_by_history_index,
        history_identities=profile.history_identities,
        author_keys=profile.author_keys,
        history_index_by_identity=profile.history_index_by_identity,
        author_history_indices=profile.author_history_indices,
        positive_titles=profile.positive_titles,
        negative_titles=profile.negative_titles,
        history_rows=rows,
        history_read_ids=profile.history_read_ids,
        contributor_keys=profile.contributor_keys,
        legacy_author_keys=profile.legacy_author_keys,
    )
