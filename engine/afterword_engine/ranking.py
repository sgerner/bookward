"""Pure, bounded recommendation ranking from read and candidate embeddings."""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

import numpy as np

from .identity import book_author_identity_key, book_identity
from .read_dates import read_day as _read_day
from .subjects import normalize_subjects, resolve_subject_label, subject_display_map


_BATCH_SIZE = 64
_KERNEL_NEIGHBORS = 40
_KERNEL_POWER = 8
_KERNEL_SCORE_PER_STAR = 10
_KERNEL_FULL_HISTORY = 100
_KERNEL_ESS_PRIOR = 5.0
_RECENCY_TIMESCALE_YEARS = 8
_RECENCY_SCORE_PER_STAR = 20
_POSITIVE_EXPLANATION_MIN_SIMILARITY = 0.25
_NEGATIVE_EXPLANATION_MIN_SIMILARITY = 0.25
_NEGATIVE_EXPLANATION_MEDIAN_MARGIN = 0.12
_LEGACY_PERSONALIZATION_PREFIXES = (
    "Raised using your saved, imported, or positively rated books",
    "Raised using books you saved, imported, or positively rated",
)
_PERSONALIZATION_POSITIVE_PREFIX = "Raised using books you shortlisted, added to Librarr, or rated highly"
_LEGACY_FATIGUE_REASON = "Lowered slightly after appearing on several recent days without a decision"
_FATIGUE_REASON = "Lowered after appearing on several recent days without a decision"
_PAREN_DETAILS_RE = re.compile(r"^((?:Raised|Lowered) using [^(]+\()([^()]+)(\))$")


def _normalize_feature_token(
    token: str,
    *,
    subject_labels: dict[str, str],
    candidate_author: str,
) -> str:
    stripped = token.strip()
    if stripped.startswith("subject "):
        raw_subject = stripped[len("subject "):].strip()
        display_subject = resolve_subject_label(raw_subject, subject_labels)
        return f"subject {display_subject}" if display_subject else stripped
    if stripped.startswith("author "):
        raw_author = stripped[len("author "):].strip()
        candidate_key = book_author_identity_key(candidate_author)
        if candidate_author and candidate_key and book_author_identity_key(raw_author) == candidate_key:
            return f"author {candidate_author}"
        return stripped
    return stripped


def _parse_era_decade(value: object) -> int | None:
    if isinstance(value, (bool, np.bool_)):
        return None
    if isinstance(value, (int, np.integer)):
        year = int(value)
    elif isinstance(value, str) and value.strip():
        match = re.match(r"^(\d{4})", value.strip())
        if not match:
            return None
        year = int(match.group(1))
    else:
        return None
    return (year // 10) * 10 if 1000 <= year <= 2100 else None


def format_era_explanation(year_value: object, *, positive: bool) -> str:
    """Format a plain-language publication-era reason without validation jargon."""
    decade = _parse_era_decade(year_value)
    if positive:
        if decade is not None:
            return f"Matches your high ratings for books from the {decade}s"
        return "Matches a publication era you tend to rate highly"
    if decade is not None:
        return f"Reduced: books from the {decade}s tend to score lower in your reading history"
    return "Reduced: books from this publication era tend to score lower in your reading history"


def is_caveat_explanation(text: str) -> bool:
    """Return True when an explanation string is a negative caveat or confidence warning."""
    lowered = str(text or "").strip().casefold()
    return (
        lowered.startswith("reduced:")
        or lowered.startswith("lowered ")
        or lowered.startswith("ranking confidence reduced")
        or "mixed ratings in your reading history" in lowered
    )


def normalize_explanation_items(
    explanation: object,
    *,
    genres: object = None,
    author: object = None,
    release_date: object = None,
    first_publication_year: object = None,
) -> list[str]:
    """Rewrite stale stored jargon and order positive reasons ahead of source and caveats."""
    if not isinstance(explanation, list):
        return []
    subject_labels = subject_display_map(genres, limit=8) if genres is not None else {}
    candidate_author = str(author or "").strip()
    year_hint = first_publication_year if first_publication_year is not None else release_date

    positives: list[str] = []
    sources: list[str] = []
    serving_notes: list[str] = []
    caveats: list[str] = []
    seen: set[str] = set()

    for raw in explanation:
        item = str(raw or "").strip()
        if not item:
            continue
        lowered_raw = item.casefold()
        if item == _LEGACY_FATIGUE_REASON:
            item = _FATIGUE_REASON
        elif "held-out ratings" in lowered_raw:
            is_negative_era = lowered_raw.startswith("reduced") or bool(
                re.search(r"(?:adjusted\s*)?-\d", lowered_raw)
            )
            item = format_era_explanation(year_hint, positive=not is_negative_era)
        else:
            for legacy_prefix in _LEGACY_PERSONALIZATION_PREFIXES:
                if item.startswith(legacy_prefix):
                    item = _PERSONALIZATION_POSITIVE_PREFIX + item[len(legacy_prefix):]
                    break

        paren_match = _PAREN_DETAILS_RE.match(item)
        if paren_match:
            prefix, raw_details, suffix = paren_match.groups()
            normalized_tokens = [
                _normalize_feature_token(
                    part,
                    subject_labels=subject_labels,
                    candidate_author=candidate_author,
                )
                for part in raw_details.split(",")
            ]
            item = f"{prefix}{', '.join(normalized_tokens)}{suffix}"

        if item in seen:
            continue
        seen.add(item)

        lowered = item.casefold()
        if is_caveat_explanation(item):
            caveats.append(item)
        elif lowered.startswith("from "):
            sources.append(item)
        elif lowered.startswith("moved up "):
            serving_notes.append(item)
        else:
            positives.append(item)

    return [*positives, *sources, *serving_notes, *caveats]


def normalized_vector_matrix(vectors: Sequence[Sequence[float]], dimensions: int | None = None) -> np.ndarray:
    """Validate vectors and return row-normalized float32 vectors."""
    if len(vectors) == 0:
        return np.empty((0, dimensions or 0), dtype=np.float32)
    try:
        with np.errstate(over="ignore", invalid="ignore"):
            matrix = np.asarray(vectors, dtype=np.float64)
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
            return _empty_read_profile(self.dimensions, retain_full_rows=retain_full_rows)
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
            np.flatnonzero(rating_values >= 4).astype(np.int64, copy=False)
        )
        negative_history_indices = _freeze_array(
            np.flatnonzero((rating_values > 0) & (rating_values <= 2)).astype(np.int64, copy=False)
        )
        non_negative_history_indices = _freeze_array(
            np.flatnonzero(rating_values > 2).astype(np.int64, copy=False)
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
        for pos, akey in enumerate(author_keys):
            author_buckets.setdefault(akey, []).append(pos)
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
        )


def _empty_read_profile(dimensions: int, *, retain_full_rows: bool = True) -> ReadProfile:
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
    )


def _top_weighted(values: np.ndarray, default: float = 0.0) -> np.ndarray:
    if values.shape[1] == 0:
        return np.full(values.shape[0], default, dtype=np.float32)
    count = min(5, values.shape[1])
    top = np.partition(values, -count, axis=1)[:, -count:]
    weights = np.maximum(top, 0) + 1e-4
    return (top * weights).sum(axis=1) / weights.sum(axis=1)


def _select_top_neighbors(row_all: np.ndarray, k: int, *, unmasked: bool) -> np.ndarray:
    """Select the top-k neighbor indices sorted by (-similarity, index)."""
    n_total = len(row_all)
    if unmasked and n_total <= _KERNEL_NEIGHBORS:
        selected = np.arange(n_total, dtype=np.int64)
    else:
        pivot = n_total - k
        part = np.argpartition(row_all, pivot)
        above = part[pivot:]
        cutoff = row_all[part[pivot]]
        greater = above[row_all[above] > cutoff]
        needed = k - len(greater)
        tied = np.flatnonzero(row_all == cutoff)[:needed]
        selected = np.concatenate((greater, tied)) if len(greater) else tied
    order = np.lexsort((selected, -row_all[selected]))
    return selected[order]


def _metadata_confidence(candidate: dict[str, Any]) -> float:
    """Estimate how much catalog evidence supports the candidate text."""

    identity = candidate.get("catalog_confidence", candidate.get("quality_score"))
    if identity is None:
        # Keep the pure ranker useful for callers without the catalog ledger.
        return 1.0
    try:
        identity_confidence = min(1.0, max(0.0, float(identity)))
    except (TypeError, ValueError):
        identity_confidence = 0.0
    description = " ".join(str(candidate.get("description") or "").split())
    description_confidence = min(1.0, len(description) / 400.0)
    subject_confidence = min(
        1.0, len(normalize_subjects(candidate.get("genres"), limit=8)) / 4.0
    )
    return round(
        0.45 * identity_confidence
        + 0.40 * description_confidence
        + 0.15 * subject_confidence,
        4,
    )


def _duplicate_read_sort_key(read: Mapping[str, Any]) -> tuple[int, int, Any]:
    day = _read_day(read.get("read_at"))
    read_id = read.get("id", 0)
    return (
        0 if day is not None else 1,
        -day.toordinal() if day is not None else 0,
        0 if read_id is None else read_id,
    )


def prepare_read_profile(
    reads: Sequence[Mapping[str, Any]],
    read_vectors: Sequence[Sequence[float]],
    *,
    retain_full_rows: bool = True,
) -> ReadProfile:
    """Normalize read vectors, deduplicate identities, and parse read dates once."""
    if len(reads) != len(read_vectors):
        raise ValueError("items and embedding vectors must have equal lengths")
    read_matrix = normalized_vector_matrix(read_vectors)
    dimensions = int(read_matrix.shape[1])
    if not reads:
        return _empty_read_profile(dimensions, retain_full_rows=retain_full_rows)

    unique: dict[
        str, tuple[tuple[int, int, Any], Any, float, float, str, Mapping[str, Any], int]
    ] = {}
    for row_index, read in enumerate(reads):
        rating = float(read.get("rating") or 0)
        if not 1 <= rating <= 5:
            continue
        identity = book_identity(read.get("title", ""), read.get("author", ""))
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
                read,
                row_index,
            )

    if not unique:
        return _empty_read_profile(dimensions, retain_full_rows=retain_full_rows)

    # Ignore unrated/out-of-range values and resolve similarity ties by read id.
    history = sorted(unique.values(), key=lambda entry: entry[1])
    size = len(history)
    matrix_rows = np.fromiter((entry[6] for entry in history), dtype=np.int64, count=size)
    all_matrix = _freeze_array(read_matrix[matrix_rows])
    rating_values = _freeze_array(
        np.fromiter((entry[2] for entry in history), dtype=np.float64, count=size)
    )
    rating_sum = float(rating_values.sum())
    read_ordinals = _freeze_array(
        np.fromiter((entry[3] for entry in history), dtype=np.float64, count=size)
    )
    positive_history_indices = _freeze_array(
        np.flatnonzero(rating_values >= 4).astype(np.int64, copy=False)
    )
    negative_history_indices = _freeze_array(
        np.flatnonzero((rating_values > 0) & (rating_values <= 2)).astype(np.int64, copy=False)
    )
    non_negative_history_indices = _freeze_array(
        np.flatnonzero(rating_values > 2).astype(np.int64, copy=False)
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
    history_index_by_identity = MappingProxyType(
        {ident: index for index, ident in enumerate(identities)}
    )
    author_buckets: dict[str, list[int]] = {}
    author_keys_list: list[str] = []
    canonical_author_intern: dict[str, str] = {}
    for index, ident in enumerate(identities):
        _, _, raw_akey = ident.partition("\x1f")
        akey = canonical_author_intern.setdefault(raw_akey, raw_akey)
        author_keys_list.append(akey)
        author_buckets.setdefault(akey, []).append(index)
    author_keys = tuple(author_keys_list)
    author_history_indices = MappingProxyType(
        {akey: tuple(indices) for akey, indices in author_buckets.items()}
    )
    positive_titles = tuple(
        history[int(p)][5].get("title", "a highly rated book")
        for p in positive_history_indices.tolist()
    )
    negative_titles = tuple(
        history[int(n)][5].get("title", "a low-rated book")
        for n in negative_history_indices.tolist()
    )
    history_rows = tuple(entry[5] for entry in history) if retain_full_rows else None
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
    )


def _rehydrate_profile_rows(
    profile: ReadProfile, reads: Sequence[Mapping[str, Any]]
) -> ReadProfile:
    unique: dict[str, tuple[tuple[int, int, Any], Mapping[str, Any]]] = {}
    for read in reads:
        if not 1 <= float(read.get("rating") or 0) <= 5:
            continue
        identity = book_identity(read.get("title", ""), read.get("author", ""))
        if identity not in profile.history_index_by_identity:
            continue
        dedup_key = _duplicate_read_sort_key(read)
        previous = unique.get(identity)
        if previous is None or dedup_key < previous[0]:
            unique[identity] = (dedup_key, read)
    if len(unique) != profile.size:
        raise ValueError("reads do not match read_profile identities")
    rows = tuple(unique[ident][1] for ident in profile.history_identities)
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
    )


def rank_candidates(
    reads: Sequence[dict[str, Any]],
    read_vectors: Sequence[Sequence[float]],
    candidates: Sequence[dict[str, Any]],
    candidate_vectors: Sequence[Sequence[float]],
    *,
    exclude_candidate_identity: bool = False,
    publication_era: bool = True,
    read_profile: ReadProfile | None = None,
) -> list[dict[str, Any]]:
    """Rank candidates using positive/negative neighborhoods and author affinity.

    The returned rows contain the original candidate fields plus ``score`` and
    ``explanation``. Duplicate read identities are deterministically reduced to
    the newest valid completion day (falling back to the lowest read id), which
    keeps repeated imports from overweighting history.
    ``exclude_candidate_identity`` supports leave-one-out scoring for books that
    are already in the read history.
    """
    if read_profile is None:
        if len(reads) != len(read_vectors) or len(candidates) != len(candidate_vectors):
            raise ValueError("items and embedding vectors must have equal lengths")
        if not candidates:
            return []
        profile = prepare_read_profile(reads, read_vectors)
    else:
        if not isinstance(read_profile, ReadProfile):
            raise TypeError("read_profile must be a ReadProfile instance")
        if (read_vectors and len(reads) != len(read_vectors)) or len(
            candidates
        ) != len(candidate_vectors):
            raise ValueError("items and embedding vectors must have equal lengths")
        if not candidates:
            return []
        profile = read_profile

    dimensions = profile.dimensions
    candidate_matrix = normalized_vector_matrix(candidate_vectors, dimensions or None)

    era_fit = None
    # History diagnostics deliberately omit this fitted feature: fitting its
    # gates with the target's own rating would leak the leave-one-out label.
    # Prediction validation inside the era model also uses the baseline only.
    if publication_era and not exclude_candidate_identity and any(
        item.get("first_publication_year") is not None for item in candidates
    ):
        from .publication_era_signal import fit_publication_era_signal

        era_profile = profile
        if era_profile.history_rows is None and era_profile.size > 0:
            if not reads:
                raise ValueError(
                    "read_profile must retain full rows when publication_era is enabled"
                )
            if len(reads) == len(read_vectors):
                era_profile = prepare_read_profile(reads, read_vectors, retain_full_rows=True)
            else:
                era_profile = _rehydrate_profile_rows(era_profile, reads)

        era_rows = list(era_profile.history_rows or ())
        era_vector_rows = [era_profile.all_matrix[idx] for idx in range(era_profile.size)]
        row_index_by_obj_id = {id(row): idx for idx, row in enumerate(era_rows)}
        era_titles = [row.get("title", "") for row in era_rows]
        era_authors = [row.get("author", "") for row in era_rows]
        era_read_ats = [row.get("read_at") for row in era_rows]
        era_ratings = era_profile.rating_values

        def baseline_score(history_rows, history_vectors, query_rows, query_vectors):
            subset_indices: list[int] | None = None
            if len(history_rows) > 0 and len(history_rows) == len(history_vectors):
                matched: list[int] = []
                prev_idx = -1
                for h_row, h_vec in zip(history_rows, history_vectors):
                    idx = row_index_by_obj_id.get(id(h_row))
                    if (
                        idx is None
                        or idx <= prev_idx
                        or h_vec is not era_vector_rows[idx]
                        or h_row.get("title", "") != era_titles[idx]
                        or h_row.get("author", "") != era_authors[idx]
                        or h_row.get("read_at") != era_read_ats[idx]
                        or float(h_row.get("rating") or 0) != float(era_ratings[idx])
                    ):
                        matched = []
                        break
                    prev_idx = idx
                    matched.append(idx)
                if matched:
                    subset_indices = matched

            if subset_indices is not None:
                fold_profile = era_profile.subset(subset_indices, retain_full_rows=False)
                return [
                    item["score"]
                    for item in rank_candidates(
                        (),
                        (),
                        query_rows,
                        query_vectors,
                        exclude_candidate_identity=True,
                        publication_era=False,
                        read_profile=fold_profile,
                    )
                ]
            return [
                item["score"]
                for item in rank_candidates(
                    history_rows,
                    history_vectors,
                    query_rows,
                    query_vectors,
                    exclude_candidate_identity=True,
                    publication_era=False,
                )
            ]

        era_fit = fit_publication_era_signal(
            era_rows,
            era_vector_rows,
            baseline_score,
        )

    n_total = profile.size
    rating_values = profile.rating_values
    rating_sum = profile.rating_sum
    profile_global_mean = (rating_sum / n_total) if n_total else 3.0
    read_ordinals = profile.read_ordinals
    all_matrix = profile.all_matrix
    pos_matrix = profile.pos_matrix
    neg_matrix = profile.neg_matrix
    pos_count = int(pos_matrix.shape[0])
    neg_count = int(neg_matrix.shape[0])
    non_negative_history_indices = profile.non_negative_history_indices
    pos_col_by_idx = profile.positive_column_by_history_index
    neg_col_by_idx = profile.negative_column_by_history_index
    history_index_by_identity = profile.history_index_by_identity
    author_history_indices = profile.author_history_indices
    positive_titles = profile.positive_titles
    negative_titles = profile.negative_titles

    results: list[dict[str, Any]] = []
    for start in range(0, len(candidates), _BATCH_SIZE):
        batch = candidates[start : start + _BATCH_SIZE]
        batch_len = len(batch)
        vectors = candidate_matrix[start : start + batch_len]
        positive_sim = (
            vectors @ pos_matrix.T
            if pos_count
            else np.empty((batch_len, 0), dtype=np.float32)
        )
        negative_sim = (
            vectors @ neg_matrix.T
            if neg_count
            else np.empty((batch_len, 0), dtype=np.float32)
        )
        all_sim = (
            vectors @ all_matrix.T
            if n_total
            else np.empty((batch_len, 0), dtype=np.float32)
        )
        if pos_count:
            batch_pos_argmax = np.argmax(positive_sim, axis=1)
            batch_pos_max = positive_sim[np.arange(batch_len), batch_pos_argmax]
            batch_pos_top = _top_weighted(positive_sim, default=0.25)
        if neg_count:
            batch_neg_argmax = np.argmax(negative_sim, axis=1)
            batch_neg_max = negative_sim[np.arange(batch_len), batch_neg_argmax]

        for offset, candidate in enumerate(batch):
            if exclude_candidate_identity:
                candidate_identity = book_identity(
                    candidate.get("title", ""), candidate.get("author", "")
                )
                _, _, author_key = candidate_identity.partition("\x1f")
                excluded_index = history_index_by_identity.get(candidate_identity)
            else:
                _, _, author_key = book_identity(
                    "", candidate.get("author", "")
                ).partition("\x1f")
                excluded_index = None

            excluded_pos_col = (
                int(pos_col_by_idx[excluded_index])
                if excluded_index is not None
                else -1
            )
            if pos_count == 0:
                has_positives = False
                positive_nearest_col = -1
                actual_positive_max = 0.0
                positive_top = 0.25
            elif excluded_pos_col < 0:
                has_positives = True
                positive_nearest_col = int(batch_pos_argmax[offset])
                actual_positive_max = float(batch_pos_max[offset])
                positive_top = float(batch_pos_top[offset])
            else:
                pos_eff = pos_count - 1
                if pos_eff <= 0:
                    has_positives = False
                    positive_nearest_col = -1
                    actual_positive_max = 0.0
                    positive_top = 0.25
                else:
                    has_positives = True
                    row_pos = positive_sim[offset]
                    saved_pos = row_pos[excluded_pos_col]
                    row_pos[excluded_pos_col] = -np.inf
                    try:
                        positive_nearest_col = int(np.argmax(row_pos))
                        actual_positive_max = float(row_pos[positive_nearest_col])
                        top_count = min(5, pos_eff)
                        top = np.partition(row_pos, -top_count)[-top_count:]
                        weights = np.maximum(top, 0) + 1e-4
                        positive_top = float((top * weights).sum() / weights.sum())
                    finally:
                        row_pos[excluded_pos_col] = saved_pos

            excluded_neg_col = (
                int(neg_col_by_idx[excluded_index])
                if excluded_index is not None
                else -1
            )
            if neg_count == 0:
                has_negatives = False
                negative_nearest_col = -1
                negative_max = 0.0
            elif excluded_neg_col < 0:
                has_negatives = True
                negative_nearest_col = int(batch_neg_argmax[offset])
                negative_max = float(batch_neg_max[offset])
            else:
                neg_eff = neg_count - 1
                if neg_eff <= 0:
                    has_negatives = False
                    negative_nearest_col = -1
                    negative_max = 0.0
                else:
                    has_negatives = True
                    row_neg = negative_sim[offset]
                    saved_neg = row_neg[excluded_neg_col]
                    row_neg[excluded_neg_col] = -np.inf
                    try:
                        negative_nearest_col = int(np.argmax(row_neg))
                        negative_max = float(row_neg[negative_nearest_col])
                    finally:
                        row_neg[excluded_neg_col] = saved_neg

            author_indices = author_history_indices.get(author_key)
            if author_indices:
                author_ratings = [
                    float(rating_values[index])
                    for index in author_indices
                    if index != excluded_index
                ]
            else:
                author_ratings = []
            if author_ratings:
                author_mean = sum(author_ratings) / len(author_ratings)
            else:
                author_mean = 0.0

            n_eff = n_total - (1 if excluded_index is not None else 0)
            if n_eff <= 0:
                global_mean = 3.0
            elif excluded_index is None:
                global_mean = profile_global_mean
            else:
                global_mean = (rating_sum - float(rating_values[excluded_index])) / n_eff

            author_delta = (
                (len(author_ratings) * author_mean + 5 * global_mean)
                / (len(author_ratings) + 5)
                - global_mean
                if author_ratings
                else 0.0
            )

            row_all = all_sim[offset]
            kernel_effective_sample_size = 0.0
            neighbors: np.ndarray | None = None
            if n_eff > 0:
                saved_all = None
                if excluded_index is not None:
                    saved_all = row_all[excluded_index]
                    row_all[excluded_index] = -np.inf
                try:
                    if float(row_all.max()) > 0.0:
                        k = min(_KERNEL_NEIGHBORS, n_eff)
                        neighbors = _select_top_neighbors(
                            row_all, k, unmasked=excluded_index is None
                        )
                finally:
                    if excluded_index is not None:
                        row_all[excluded_index] = saved_all

            if neighbors is not None:
                similarities = np.maximum(row_all[neighbors].astype(np.float64), 0)
                kernel_weights = (similarities + 1e-8) ** _KERNEL_POWER
                neighbor_ratings = rating_values[neighbors]
                kernel_weight_sum = kernel_weights.sum()
                kernel_rating = float(
                    np.dot(kernel_weights, neighbor_ratings) / kernel_weight_sum
                )
                kernel_effective_sample_size = float(
                    kernel_weight_sum ** 2 / np.dot(kernel_weights, kernel_weights)
                )
                neighbor_days = read_ordinals[neighbors]
                known = np.isfinite(neighbor_days)
                if known.any():
                    # The query-date factor cancels after normalization; only
                    # relative ages among these neighbors affect the rating.
                    ages = np.maximum(
                        0, (neighbor_days[known].max() - neighbor_days) / 365.25
                    )
                    ages[~known] = np.median(ages[known])
                    recent_weights = kernel_weights * np.exp(
                        -ages / _RECENCY_TIMESCALE_YEARS
                    )
                    recent_rating = float(
                        np.dot(recent_weights, neighbor_ratings) / recent_weights.sum()
                    )
                else:
                    recent_rating = kernel_rating
                local = neighbors[: min(5, len(neighbors))]
                weights = np.maximum(row_all[local], 0) + 1e-4
                local_rating = float(
                    np.dot(weights, rating_values[local]) / weights.sum()
                )
            else:
                local_rating = 3.0
                kernel_rating = global_mean
                recent_rating = global_mean

            score = (
                42
                + 48 * positive_top
                - 24 * negative_max
                + 3.5 * (local_rating - 3)
                + 3.5 * author_delta
            )
            # The historical comparison begins at 100 reads. Ramp in the new
            # term for smaller libraries, where one neighbor is weak evidence.
            history_scale = min(1.0, n_eff / _KERNEL_FULL_HISTORY)
            kernel_strength = _KERNEL_SCORE_PER_STAR * history_scale
            kernel_confidence = kernel_effective_sample_size / (
                kernel_effective_sample_size + _KERNEL_ESS_PRIOR
            )
            score += kernel_strength * (kernel_rating - global_mean) * kernel_confidence
            recency_strength = _RECENCY_SCORE_PER_STAR * history_scale
            score += recency_strength * (recent_rating - kernel_rating)
            score += (float(candidate.get("source_weight") or 1) - 1) * 5
            metadata_confidence = _metadata_confidence(candidate)
            # Sparse catalog records produce weak text vectors. Shrink their
            # ranking signal toward a neutral score instead of letting a
            # title-only match dominate the top of discovery.
            score = 50 + metadata_confidence * (score - 50)
            era_adjustment = (
                era_fit.adjustment(candidate.get("first_publication_year"))
                if era_fit is not None
                else 0.0
            )
            if era_adjustment:
                # Validate and deploy the same one-decimal baseline scale.
                score = round(max(0.0, min(100.0, score)), 1) + era_adjustment
            score = max(0.0, min(100.0, score))
            positive_reasons: list[str] = []
            source_reasons: list[str] = []
            caveat_reasons: list[str] = []

            if any(rating >= 4 for rating in author_ratings):
                if any(rating <= 2 for rating in author_ratings):
                    caveat_reasons.append(
                        "This author has mixed ratings in your reading history"
                    )
                else:
                    positive_reasons.append("You rated a book by this author highly")
            elif (
                author_ratings
                and all(rating <= 2 for rating in author_ratings)
                and author_delta < 0
            ):
                caveat_reasons.append(
                    "Reduced: you rated a book by this author poorly"
                    if len(author_ratings) == 1
                    else "Reduced: you rated books by this author poorly"
                )

            if has_positives and actual_positive_max > _POSITIVE_EXPLANATION_MIN_SIMILARITY:
                positive_reasons.append(
                    f"Closest highly rated title: {positive_titles[positive_nearest_col]}"
                )

            if (
                has_negatives
                and negative_max > _NEGATIVE_EXPLANATION_MIN_SIMILARITY
                and (negative_max >= actual_positive_max or score < 50.0)
            ):
                if n_eff > 1 and len(non_negative_history_indices):
                    if excluded_index is None:
                        unmasked_all = row_all
                        non_neg_sims = row_all[non_negative_history_indices]
                    else:
                        unmasked_all = np.concatenate(
                            (row_all[:excluded_index], row_all[excluded_index + 1 :])
                        )
                        if rating_values[excluded_index] > 2:
                            excl_pos = int(
                                np.searchsorted(
                                    non_negative_history_indices, excluded_index
                                )
                            )
                            if len(non_negative_history_indices) > 1:
                                non_neg_sims = np.concatenate(
                                    (
                                        row_all[
                                            non_negative_history_indices[:excl_pos]
                                        ],
                                        row_all[
                                            non_negative_history_indices[excl_pos + 1 :]
                                        ],
                                    )
                                )
                            else:
                                non_neg_sims = np.empty(0, dtype=np.float32)
                        else:
                            non_neg_sims = row_all[non_negative_history_indices]
                    if len(non_neg_sims):
                        baseline_similarity = max(
                            0.0,
                            min(
                                float(np.median(unmasked_all)),
                                float(np.median(non_neg_sims)),
                            ),
                        )
                    else:
                        baseline_similarity = 0.0
                else:
                    baseline_similarity = 0.0

                if (
                    negative_max
                    > baseline_similarity + _NEGATIVE_EXPLANATION_MEDIAN_MARGIN
                ):
                    caveat_reasons.append(
                        f"Reduced: similar to a 1–2★ book — {negative_titles[negative_nearest_col]}"
                    )

            if era_adjustment:
                era_reason = format_era_explanation(
                    candidate.get("first_publication_year"),
                    positive=era_adjustment > 0,
                )
                if era_adjustment > 0:
                    positive_reasons.append(era_reason)
                else:
                    caveat_reasons.append(era_reason)

            if candidate.get("source_name"):
                source_reasons.append(f"From {candidate['source_name']}")
            if metadata_confidence < 0.65:
                caveat_reasons.append(
                    "Ranking confidence reduced because catalog details are sparse"
                )
            explanation = [*positive_reasons, *source_reasons, *caveat_reasons]
            results.append(
                {
                    **candidate,
                    "score": round(score, 1),
                    "metadata_confidence": metadata_confidence,
                    **(
                        {
                            "publication_era": {
                                **era_fit.diagnostics,
                                "score_adjustment": round(era_adjustment, 4),
                            }
                        }
                        if era_fit is not None
                        else {}
                    ),
                    "explanation": explanation,
                }
            )
    return results
