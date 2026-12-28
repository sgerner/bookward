"""Pure, bounded vectorized recommendation ranking over precomputed read profiles."""

import re
import threading
import time
import unicodedata
from collections.abc import Iterator, Mapping, Sequence, Set as AbstractSet
from contextlib import contextmanager
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Literal

import numpy as np

from .book_reference import BookReference, ReaderProjection
from .catalog_ratings import rating_adjustment
from .open_catalog import OpenCatalog
from .reader_interests import InterestProfile, interest_explanation
from .reader_model import CalibratedReader, ReaderModel
from .short_neighbors import ShortNeighbors
from .identity import (
    _author_identity_keys_readonly,
    _clean_author_display,
    book_author_display_map,
    book_canonical_author_key,
    book_identity,
    book_identity_and_author_key,
    book_row_author_identity_keys_readonly,
)
from .read_dates import read_day as _read_day  # noqa: F401 - re-exported for callers/tests
from .read_profile import (
    NEGATIVE_RATING_MAX,
    POSITIVE_RATING_MIN,
    ReadProfile,
    empty_read_profile,
    is_usable_embedding_vector,
    normalized_vector_matrix,
    prepare_read_profile,
    rehydrate_read_profile_rows,
)
from .subjects import normalize_subjects, resolve_subject_label, subject_display_map


__all__ = [
    "LOCAL_CONFIDENCE_MIN_RATINGS",
    "SHORT_LOCAL_HISTORY_THROUGH",
    "short_local_history_limit",
    "NEGATIVE_EXPLANATION_PREFIX",
    "NEGATIVE_EXPLANATION_SEPARATOR",
    "POSITIVE_EXPLANATION_PREFIX",
    "ParsedReadExplanation",
    "ReadProfile",
    "calibrate_publication_era_with_profile",
    "empty_read_profile",
    "format_era_explanation",
    "format_negative_rating_label",
    "format_negative_read_explanation",
    "format_positive_read_explanation",
    "insert_ranked_explanation",
    "is_caveat_explanation",
    "is_read_explanation_backed",
    "normalize_explanation_items",
    "normalize_explanation_title",
    "normalized_vector_matrix",
    "parse_read_explanation",
    "prepare_read_profile",
    "rank_candidates",
    "rank_candidates_with_profile",
]


# The sparse-catalog study found mixed results for short histories.
# Count only distinct usable works left after candidate exclusions.
LOCAL_CONFIDENCE_MIN_RATINGS = 10
SHORT_LOCAL_HISTORY_THROUGH = 6
_BATCH_SIZE = 64
_KERNEL_NEIGHBORS = 40
_KERNEL_POWER = 8
_KERNEL_SCORE_PER_STAR = 10
_KERNEL_FULL_HISTORY = 100
_KERNEL_ESS_PRIOR = 5.0
_RECENCY_TIMESCALE_YEARS = 8
_RECENCY_SCORE_PER_STAR = 20
_LOCAL_WORD_WEIGHT = 0.4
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
_PAREN_DETAILS_RE = re.compile(r"^((?:Raised|Lowered) using [^(]+\()(.+)(\))$")
_DETAIL_FEATURE_SPLIT_RE = re.compile(
    r",\s*(?=(?:author|subject|era)\s+|publication\s+era\b)"
)

POSITIVE_EXPLANATION_PREFIX = "Closest highly rated title: "
NEGATIVE_EXPLANATION_PREFIX = "Reduced: similar to a "
NEGATIVE_EXPLANATION_SEPARATOR = " book — "
_NEGATIVE_EXPLANATION_RE = re.compile(
    r"^Reduced: similar to a (1[–-]2★|[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?★) book — (.+)$",
    re.DOTALL,
)


@dataclass(frozen=True, slots=True)
class ParsedReadExplanation:
    """Structured representation of a read-derived explanation line."""

    polarity: Literal["positive", "negative"]
    title: str
    normalized_title: str
    negative_rating_label: str = ""


def normalize_explanation_title(title: Any) -> str:
    """Normalize a read title for explanation-lineage indexing and matching."""
    return unicodedata.normalize("NFKC", str(title or "")).strip().casefold()


def format_positive_read_explanation(title: str) -> str:
    """Format the positive nearest-read explanation string without altering copy."""
    return f"{POSITIVE_EXPLANATION_PREFIX}{title}"


def format_negative_rating_label(rating: float) -> str:
    """Format the negative-tier rating label matching ``rank_candidates_with_profile``."""
    value = float(rating)
    if 1.0 <= value <= 2.0 and value.is_integer():
        return "1–2★"
    return f"{value:g}★"


def format_negative_read_explanation(rating: float, title: str) -> str:
    """Format the negative nearest-read explanation string without altering copy."""
    return (
        f"{NEGATIVE_EXPLANATION_PREFIX}"
        f"{format_negative_rating_label(rating)}"
        f"{NEGATIVE_EXPLANATION_SEPARATOR}{title}"
    )


def parse_read_explanation(reason: Any) -> ParsedReadExplanation | None:
    """Parse a positive or negative read-derived explanation line, if recognized."""
    if not isinstance(reason, str) or not reason:
        return None
    if reason.startswith(POSITIVE_EXPLANATION_PREFIX):
        title = reason[len(POSITIVE_EXPLANATION_PREFIX) :]
        normalized_title = normalize_explanation_title(title)
        if not normalized_title:
            return None
        return ParsedReadExplanation(
            polarity="positive",
            title=title,
            normalized_title=normalized_title,
            negative_rating_label="",
        )
    if reason.startswith(NEGATIVE_EXPLANATION_PREFIX):
        match = _NEGATIVE_EXPLANATION_RE.match(reason)
        if match is None:
            return None
        raw_label, title = match.group(1), match.group(2)
        normalized_title = normalize_explanation_title(title)
        if not normalized_title:
            return None
        label = "1–2★" if raw_label == "1-2★" else raw_label
        return ParsedReadExplanation(
            polarity="negative",
            title=title,
            normalized_title=normalized_title,
            negative_rating_label=label,
        )
    return None


def is_read_explanation_backed(
    parsed: ParsedReadExplanation,
    *,
    remaining_positive_titles: AbstractSet[str],
    remaining_negative_title_labels: AbstractSet[tuple[str, str]],
) -> bool:
    """Return True when a remaining rated read still backs ``parsed``."""
    if parsed.polarity == "positive":
        return parsed.normalized_title in remaining_positive_titles
    return (
        parsed.normalized_title,
        parsed.negative_rating_label,
    ) in remaining_negative_title_labels


def _normalize_feature_token(
    token: str,
    *,
    subject_labels: dict[str, str],
    author_labels: dict[str, str],
) -> str:
    stripped = token.strip()
    if stripped.startswith("subject "):
        raw_subject = stripped[len("subject "):].strip()
        display_subject = resolve_subject_label(raw_subject, subject_labels)
        return f"subject {display_subject}" if display_subject else stripped
    if stripped.startswith("author "):
        raw_author = stripped[len("author "):].strip()
        raw_keys = _author_identity_keys_readonly(raw_author)
        if len(raw_keys) == 1:
            raw_key = next(iter(raw_keys))
            if raw_key in author_labels:
                return f"author {author_labels[raw_key]}"
        single_map = book_author_display_map(raw_author, include_secondary=True)
        if len(single_map) == 1:
            only_label = next(iter(single_map.values()))
            if only_label and only_label != raw_author:
                return f"author {only_label}"
        cleaned_raw = _clean_author_display(raw_author)
        if cleaned_raw and cleaned_raw != raw_author:
            return f"author {cleaned_raw}"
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
        or lowered.startswith("llm delta (-")
        or lowered.startswith("llm rerank (-")
        or "mixed ratings in your reading history" in lowered
    )


def normalize_explanation_items(
    explanation: object,
    *,
    genres: object = None,
    author: object = None,
    additional_authors: object = None,
    release_date: object = None,
    first_publication_year: object = None,
) -> list[str]:
    """Rewrite stale stored jargon and order positive reasons ahead of source and caveats."""
    if not isinstance(explanation, list):
        return []
    subject_labels: dict[str, str] | None = None
    author_labels: dict[str, str] | None = None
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
            if subject_labels is None:
                subject_labels = (
                    subject_display_map(genres, limit=8) if genres is not None else {}
                )
            if author_labels is None:
                author_labels = book_author_display_map(
                    author, additional_authors, include_secondary=True
                )
            prefix, raw_details, suffix = paren_match.groups()
            normalized_tokens = [
                _normalize_feature_token(
                    part,
                    subject_labels=subject_labels,
                    author_labels=author_labels,
                )
                for part in _DETAIL_FEATURE_SPLIT_RE.split(raw_details)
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


def insert_ranked_explanation(
    existing_list: list[str],
    message: str,
    *,
    positive: bool,
    legacy_append: bool = False,
) -> list[str]:
    """Insert an explanation ahead of source notes and caveats unless appended."""
    if message in existing_list:
        return existing_list
    if legacy_append or not positive or not existing_list:
        return [*existing_list, message]
    insert_at = next(
        (
            idx
            for idx, line in enumerate(existing_list)
            if line.strip().casefold().startswith("from ")
            or line.strip().casefold().startswith("moved up ")
            or is_caveat_explanation(line)
        ),
        len(existing_list),
    )
    return [
        *existing_list[:insert_at],
        message,
        *existing_list[insert_at:],
    ]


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


def short_local_history_limit(
    *, local: bool, book_reference, reader_model, open_catalog,
) -> int | None:
    """Return the production cap only when every required reference is loaded."""
    if (
        local
        and book_reference is not None
        and reader_model is not None
        and open_catalog is not None
        and getattr(open_catalog, "library", None) is not None
    ):
        return SHORT_LOCAL_HISTORY_THROUGH
    return None


def _catalog_identity_confidence(candidate: Mapping[str, Any]) -> float | None:
    identity = candidate.get("catalog_confidence", candidate.get("quality_score"))
    if identity is None:
        return None
    try:
        return min(1.0, max(0.0, float(identity)))
    except (TypeError, ValueError):
        return 0.0


def _metadata_confidence(candidate: Mapping[str, Any]) -> float:
    """Estimate how much catalog evidence supports the candidate text."""
    identity_confidence = _catalog_identity_confidence(candidate)
    if identity_confidence is None:
        # Keep the pure ranker useful for callers without the catalog ledger.
        return 1.0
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


def _personal_confidence(
    text_confidence: float,
    identity_confidence: float | None,
    points: float,
    rated: int,
    known_author: bool,
    *,
    positive_share: float = 0.5,
) -> float:
    """Recover some direct preference evidence when only the text is sparse."""
    gap = max(0.0, (identity_confidence or 0.0) - text_confidence)
    support = min(1.0, rated / 10)
    if points > 0:
        # A page of weak positive matches should not crowd out alternatives.
        # The neighborhood also rewards familiar authors in a large library.
        support *= positive_share
        if known_author:
            support *= max(0.5, 1.0 - rated / _KERNEL_FULL_HISTORY)
    return text_confidence + support * gap


def _short_word_confirmation(
    similarities: np.ndarray,
    ratings: np.ndarray,
    excluded: Sequence[int],
    author_ratings: Sequence[float],
) -> float:
    """Signed support from the few exact-word matches in a short library."""
    author = int(any(stars >= POSITIVE_RATING_MIN for stars in author_ratings))
    author -= int(any(stars <= NEGATIVE_RATING_MAX for stars in author_ratings))
    # One neutral match shrinks weak overlaps. A disliked match counts
    # twice against a boost, even for a reader who mostly rates highly.
    support, signed = 1.0, 0.0
    for i, value in enumerate(similarities):
        weight = float(value)
        if weight <= 0 or i in excluded:
            continue
        support += weight
        if ratings[i] >= POSITIVE_RATING_MIN:
            signed += weight
        elif ratings[i] <= NEGATIVE_RATING_MAX:
            signed -= 2 * weight
    return max(-5.0, min(5.0, 1.5 * author + 4 * signed / support))


def _first_rating_confidence(text: float, identity: float, points: float) -> float:
    """Recover part of the metadata discount on at most six points of direct evidence."""
    gap = max(0.0, identity - text)
    recovered = min(gap, 0.5 * gap + 0.125 * identity)
    return text + recovered * 6.0 / max(6.0, abs(points))


def _first_reference_points(points: float, identity: float, has_work: bool) -> float:
    """Keep the existing work and author caps, including at full identity confidence."""
    limit = 22.0 if has_work else 6.0
    # Calibration currently requires five work matches. Do not pull a
    # stronger archived estimate back toward this short-history ceiling.
    if abs(points) >= limit:
        return points
    target = min(limit, max(-limit, 1.4 * points))
    return points + identity * min(2.0, max(-3.0, target - points))


_UNSET = object()


_BLAS_LIMIT_LOCK = threading.Lock()
_BLAS_LIMIT_DEPTH = 0
_BLAS_LIMIT_CONTEXT: Any = None


@lru_cache(maxsize=1)
def _blas_controller():
    try:
        from threadpoolctl import ThreadpoolController

        return ThreadpoolController()
    except Exception:
        return None


@contextmanager
def _single_thread_blas() -> Iterator[None]:
    global _BLAS_LIMIT_DEPTH, _BLAS_LIMIT_CONTEXT
    controller = _blas_controller()
    if controller is None:
        yield
        return

    with _BLAS_LIMIT_LOCK:
        if _BLAS_LIMIT_DEPTH == 0:
            ctx = controller.limit(limits=1, user_api="blas")
            ctx.__enter__()
            _BLAS_LIMIT_CONTEXT = ctx
        _BLAS_LIMIT_DEPTH += 1

    try:
        yield
    finally:
        with _BLAS_LIMIT_LOCK:
            _BLAS_LIMIT_DEPTH -= 1
            if _BLAS_LIMIT_DEPTH == 0:
                ctx = _BLAS_LIMIT_CONTEXT
                _BLAS_LIMIT_CONTEXT = None
                if ctx is not None:
                    ctx.__exit__(None, None, None)


def _resolve_candidate_inputs(
    candidates: Sequence[dict[str, Any]],
    candidate_vectors: Sequence[Sequence[float] | None] | Mapping[int, Sequence[float] | None],
    *,
    skip_missing_vectors: bool,
    expected_dimensions: int | None = None,
) -> tuple[Sequence[dict[str, Any]], Sequence[Sequence[float]]]:
    if isinstance(candidate_vectors, Mapping):
        filtered_candidates: list[dict[str, Any]] = []
        filtered_vectors: list[Sequence[float]] = []
        if not skip_missing_vectors:
            for candidate in candidates:
                raw_id = candidate.get("id")
                if raw_id is None or isinstance(raw_id, bool):
                    raise ValueError("missing candidate embedding vector")
                vec = candidate_vectors.get(int(raw_id))
                if vec is None or len(vec) == 0:
                    raise ValueError(f"missing candidate embedding vector for id={int(raw_id)}")
                filtered_candidates.append(candidate)
                filtered_vectors.append(vec)
            return filtered_candidates, filtered_vectors

        target_dims = expected_dimensions
        for candidate in candidates:
            raw_id = candidate.get("id")
            if raw_id is None or isinstance(raw_id, bool):
                continue
            vec = candidate_vectors.get(int(raw_id))
            usable, dims = is_usable_embedding_vector(vec, target_dims)
            if not usable:
                continue
            if target_dims is None:
                target_dims = dims
            filtered_candidates.append(candidate)
            filtered_vectors.append(vec)  # type: ignore[arg-type]
        return filtered_candidates, filtered_vectors

    if len(candidates) != len(candidate_vectors):
        raise ValueError("items and embedding vectors must have equal lengths")
    if not skip_missing_vectors:
        return candidates, candidate_vectors  # type: ignore[return-value]

    filtered_candidates = []
    filtered_vectors = []
    target_dims = expected_dimensions
    for candidate, vec in zip(candidates, candidate_vectors):
        usable, dims = is_usable_embedding_vector(vec, target_dims)
        if not usable:
            continue
        if target_dims is None:
            target_dims = dims
        filtered_candidates.append(candidate)
        filtered_vectors.append(vec)  # type: ignore[arg-type]
    return filtered_candidates, filtered_vectors


def _fit_publication_era_for_profile(
    read_profile: ReadProfile,
    resolved_candidates: Sequence[dict[str, Any]],
    *,
    exclude_candidate_identity: bool = False,
    publication_era: bool = True,
    rating_preferences: bool = True,
):
    # History diagnostics deliberately omit this fitted feature: fitting its
    # gates with the target's own rating would leak the leave-one-out label.
    # Prediction validation inside the era model also uses the baseline only.
    if (
        not resolved_candidates
        or not publication_era
        or exclude_candidate_identity
        or not any(
            item.get("first_publication_year") is not None for item in resolved_candidates
        )
    ):
        return None

    from .publication_era_signal import fit_publication_era_signal

    if read_profile.history_rows is None and read_profile.size > 0:
        raise ValueError(
            "read_profile must retain full rows when publication_era is enabled"
        )
    era_profile = read_profile

    era_rows = list(era_profile.history_rows or ())
    era_vector_rows = [era_profile.all_matrix[idx] for idx in range(era_profile.size)]
    row_index_by_obj_id = {id(row): idx for idx, row in enumerate(era_rows)}
    era_titles = [row.get("title", "") for row in era_rows]
    era_authors = [row.get("author", "") for row in era_rows]
    era_read_ats = [row.get("read_at") for row in era_rows]
    era_ratings = era_profile.rating_values
    in_worker = threading.current_thread() is not threading.main_thread()
    fold_counter = 0

    def baseline_score(history_rows, history_vectors, query_rows, query_vectors):
        nonlocal fold_counter
        fold_counter += 1
        if in_worker:
            time.sleep(0.0002)
        subset_indices: list[int] | None = None
        if len(history_rows) == len(history_vectors):
            if len(history_rows) == 0:
                subset_indices = []
            else:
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
                for item in rank_candidates_with_profile(
                    fold_profile,
                    query_rows,
                    query_vectors,
                    exclude_candidate_identity=True,
                    publication_era=False,
                    rating_preferences=rating_preferences,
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
                rating_preferences=rating_preferences,
                exact_words=read_profile.words is not None,
                semantic_interests=read_profile.semantic_interests,
                legacy_author_keys=read_profile.legacy_author_keys,
                legacy_read_identity=read_profile.legacy_read_identity,
            )
        ]

    return fit_publication_era_signal(
        era_rows,
        era_vector_rows,
        baseline_score,
    )


def calibrate_publication_era_with_profile(
    read_profile: ReadProfile,
    candidates: Sequence[dict[str, Any]],
    *,
    exclude_candidate_identity: bool = False,
    publication_era: bool = True,
    rating_preferences: bool = True,
):
    """Fit the optional publication-era signal against a precomputed ``ReadProfile``."""
    if not isinstance(read_profile, ReadProfile):
        raise TypeError("read_profile must be a ReadProfile instance")
    return _fit_publication_era_for_profile(
        read_profile,
        candidates,
        exclude_candidate_identity=exclude_candidate_identity,
        publication_era=publication_era,
        rating_preferences=rating_preferences,
    )


def rank_candidates_with_profile(
    read_profile: ReadProfile,
    candidates: Sequence[dict[str, Any]],
    candidate_vectors: Sequence[Sequence[float] | None] | Mapping[int, Sequence[float] | None],
    *,
    exclude_candidate_identity: bool = False,
    publication_era: bool = True,
    rating_preferences: bool = True,
    book_reference: BookReference | None = None,
    reader_model: ReaderModel | None = None,
    open_catalog: OpenCatalog | None = None,
    reader_interests: bool = False,
    calibrated_topics: bool = False,
    min_personal_ratings: int | None = None,
    short_semantic_history: bool = False,
    short_local_history: bool = False,
    short_local_history_through: int | None = None,
    short_neighbors: bool = False,
    first_local_history: Literal["word", "personal", "full"] | None = None,
    exclude_store_labels: bool = False,
    replay_reference_signals: bool = False,
    skip_missing_vectors: bool = False,
    era_fit: Any = _UNSET,
) -> list[dict[str, Any]]:
    """Vectorized candidate ranker operating on a precomputed ``ReadProfile``."""
    if not isinstance(read_profile, ReadProfile):
        raise TypeError("read_profile must be a ReadProfile instance")

    dimensions = read_profile.dimensions
    resolved_candidates, resolved_vectors = _resolve_candidate_inputs(
        candidates,
        candidate_vectors,
        skip_missing_vectors=skip_missing_vectors,
        expected_dimensions=dimensions or None,
    )
    if len(resolved_candidates) == 0:
        return []

    in_worker = threading.current_thread() is not threading.main_thread()
    candidate_matrix = normalized_vector_matrix(resolved_vectors, dimensions or None)
    if in_worker:
        time.sleep(0.0002)

    if era_fit is _UNSET:
        era_fit = _fit_publication_era_for_profile(
            read_profile,
            resolved_candidates,
            exclude_candidate_identity=exclude_candidate_identity,
            publication_era=publication_era,
            rating_preferences=rating_preferences,
        )
    n_total = read_profile.size
    rating_values = read_profile.rating_values
    rating_sum = read_profile.rating_sum
    profile_global_mean = (rating_sum / n_total) if n_total else 3.0
    read_ordinals = read_profile.read_ordinals
    all_matrix = read_profile.all_matrix
    pos_matrix = read_profile.pos_matrix
    neg_matrix = read_profile.neg_matrix
    pos_count = int(pos_matrix.shape[0])
    neg_count = int(neg_matrix.shape[0])
    negative_history_indices = read_profile.negative_history_indices
    non_negative_history_indices = read_profile.non_negative_history_indices
    pos_col_by_idx = read_profile.positive_column_by_history_index
    neg_col_by_idx = read_profile.negative_column_by_history_index
    history_index_by_identity = read_profile.history_index_by_identity
    history_matcher = read_profile.history_matcher
    author_history_indices = read_profile.author_history_indices
    positive_titles = read_profile.positive_titles
    negative_titles = read_profile.negative_titles
    use_legacy_authors = read_profile.legacy_author_keys
    # The v4 comparison always uses the cached vectors, including when a
    # caller shares a v5 profile between both scoring policies.
    words = read_profile.words if rating_preferences else None
    projection = None
    calibrated = None
    if rating_preferences and book_reference is not None and n_total:
        with _single_thread_blas():
            projection = ReaderProjection.from_history(
                book_reference, read_profile.history_identities, rating_values
            )
            if reader_model is not None and not exclude_candidate_identity:
                calibrated = CalibratedReader.fit(projection, reader_model)

    interests = None
    if (
        reader_interests and rating_preferences and n_total >= 2 and read_profile.preferences is not None
        and (words is not None or read_profile.semantic_interests) and not replay_reference_signals
    ):
        interests = InterestProfile.fit(read_profile, open_catalog)

    neighbor_profile = None
    results: list[dict[str, Any]] = []
    for start in range(0, len(resolved_candidates), _BATCH_SIZE):
        if in_worker and start:
            time.sleep(0.0002)
        batch = resolved_candidates[start : start + _BATCH_SIZE]
        batch_len = len(batch)
        estimates: dict[int, float] = {}
        if calibrated is not None:
            with _single_thread_blas():
                estimates = calibrated.batch(batch)
        vectors = candidate_matrix[start : start + batch_len]
        if words is not None:
            all_sim = words.similarities(batch)
            positive_sim = all_sim[:, read_profile.positive_history_indices]
            negative_sim = all_sim[:, read_profile.negative_history_indices]
        else:
            with _single_thread_blas():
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

        if in_worker:
            time.sleep(0.0002)
        for offset, candidate in enumerate(batch):
            if in_worker and offset and offset % 16 == 0:
                time.sleep(0.0002)
            raw_author = candidate.get("author", "")
            # Only an explicit archive replay may supply precomputed adjustments.
            if not replay_reference_signals and (
                "book_reference" in candidate or "reader_interest" in candidate or "neighbor_signal" in candidate
            ):
                candidate = dict(candidate)
                candidate.pop("book_reference", None)
                candidate.pop("reader_interest", None)
                candidate.pop("neighbor_signal", None)
            excluded_indices: list[int] = []
            if exclude_candidate_identity:
                if use_legacy_authors:
                    candidate_identity, legacy_author_key = book_identity_and_author_key(
                        candidate.get("title", ""), raw_author
                    )
                else:
                    candidate_identity = (
                        ""
                        if history_matcher is not None
                        else book_identity(candidate.get("title", ""), raw_author)
                    )
                    legacy_author_key = ""
                if history_matcher is not None:
                    excluded_indices = history_matcher.matching_indices(candidate)
                else:
                    single_idx = history_index_by_identity.get(candidate_identity)
                    if single_idx is not None:
                        excluded_indices = [single_idx]
            else:
                legacy_author_key = (
                    book_canonical_author_key(raw_author)
                    if use_legacy_authors
                    else ""
                )

            multi_excluded = len(excluded_indices) > 1
            excluded_index = excluded_indices[0] if len(excluded_indices) == 1 else None
            excluded_index_set = set(excluded_indices) if multi_excluded else None

            if not multi_excluded:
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
            else:
                excluded_pos_cols = [
                    int(pos_col_by_idx[idx])
                    for idx in excluded_indices
                    if int(pos_col_by_idx[idx]) >= 0
                ]
                pos_eff = pos_count - len(excluded_pos_cols)
                if pos_count == 0 or pos_eff <= 0:
                    has_positives = False
                    positive_nearest_col = -1
                    actual_positive_max = 0.0
                    positive_top = 0.25
                elif not excluded_pos_cols:
                    has_positives = True
                    positive_nearest_col = int(batch_pos_argmax[offset])
                    actual_positive_max = float(batch_pos_max[offset])
                    positive_top = float(batch_pos_top[offset])
                else:
                    has_positives = True
                    row_pos = positive_sim[offset]
                    saved_pos_multi = row_pos[excluded_pos_cols].copy()
                    row_pos[excluded_pos_cols] = -np.inf
                    try:
                        positive_nearest_col = int(np.argmax(row_pos))
                        actual_positive_max = float(row_pos[positive_nearest_col])
                        top_count = min(5, pos_eff)
                        top = np.partition(row_pos, -top_count)[-top_count:]
                        weights = np.maximum(top, 0) + 1e-4
                        positive_top = float((top * weights).sum() / weights.sum())
                    finally:
                        row_pos[excluded_pos_cols] = saved_pos_multi

                excluded_neg_cols = [
                    int(neg_col_by_idx[idx])
                    for idx in excluded_indices
                    if int(neg_col_by_idx[idx]) >= 0
                ]
                neg_eff = neg_count - len(excluded_neg_cols)
                if neg_count == 0 or neg_eff <= 0:
                    has_negatives = False
                    negative_nearest_col = -1
                    negative_max = 0.0
                elif not excluded_neg_cols:
                    has_negatives = True
                    negative_nearest_col = int(batch_neg_argmax[offset])
                    negative_max = float(batch_neg_max[offset])
                else:
                    has_negatives = True
                    row_neg = negative_sim[offset]
                    saved_neg_multi = row_neg[excluded_neg_cols].copy()
                    row_neg[excluded_neg_cols] = -np.inf
                    try:
                        negative_nearest_col = int(np.argmax(row_neg))
                        negative_max = float(row_neg[negative_nearest_col])
                    finally:
                        row_neg[excluded_neg_cols] = saved_neg_multi

            author_keys = (
                (legacy_author_key,) if use_legacy_authors
                else book_row_author_identity_keys_readonly(candidate)
            )
            if len(author_keys) == 1:
                author_indices = author_history_indices.get(next(iter(author_keys)), ())
            else:
                # Count a co-written book once even when both contributors match.
                author_indices = tuple(sorted({
                    index
                    for key in author_keys
                    for index in author_history_indices.get(key, ())
                }))
            if excluded_indices and author_indices:
                author_indices = tuple(
                    i for i in author_indices if i not in excluded_indices
                )
            author_ratings = [float(rating_values[i]) for i in author_indices]
            if author_ratings:
                author_mean = sum(author_ratings) / len(author_ratings)
            else:
                author_mean = 0.0

            n_eff = n_total - len(excluded_indices)
            if n_eff <= 0:
                global_mean = 3.0
            elif not excluded_indices:
                global_mean = profile_global_mean
            elif excluded_index is not None:
                global_mean = (rating_sum - float(rating_values[excluded_index])) / n_eff
            else:
                global_mean = (
                    rating_sum - sum(float(rating_values[idx]) for idx in excluded_indices)
                ) / n_eff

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
                saved_all_multi = None
                if excluded_index is not None:
                    saved_all = row_all[excluded_index]
                    row_all[excluded_index] = -np.inf
                elif multi_excluded:
                    saved_all_multi = row_all[excluded_indices].copy()
                    row_all[excluded_indices] = -np.inf
                try:
                    if float(row_all.max()) > 0.0:
                        k = min(_KERNEL_NEIGHBORS, n_eff)
                        neighbors = _select_top_neighbors(
                            row_all, k, unmasked=not excluded_indices
                        )
                finally:
                    if excluded_index is not None:
                        row_all[excluded_index] = saved_all
                    elif saved_all_multi is not None:
                        row_all[excluded_indices] = saved_all_multi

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

            first_local = (
                first_local_history is not None and words is not None and read_profile.uses_local_topics
                and read_profile.preferences is not None and 1 <= n_eff <= 3
            )
            if first_local and neighbors is not None:
                # A single shared word can give the nearest book's rating
                # full weight even as its cosine tends to zero. Use the
                # closest remaining neighbor after all identity exclusions.
                support = min(1.0, 5.0 * float(row_all[neighbors[0]]))
                local_rating = 3.0 + support * (local_rating - 3.0)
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
            if words is not None and n_eff:
                # No shared words give no evidence either way. Preserve the
                # empty-history baseline (42 + 48 * 0.25) as the first liked
                # book replaces the vector fallback with sparse word matches.
                # Shrink only the evidence supplied by the neighborhood.
                intercept = 42 if has_positives else 54
                score = 54 + _LOCAL_WORD_WEIGHT * (score - intercept)
            # Archive the derived adjustment. Replay uses that value even
            # when the public reference is unavailable or has changed.
            reference_signal = None
            if rating_preferences and n_eff:
                if projection is not None:
                    current = projection._without(excluded_indices)
                    reference_signal = current.signal(candidate, ())
                    if (
                        reader_model is not None and reference_signal is not None
                        and reference_signal["match"] == "work"
                    ):
                        index = current.reference.works[book_identity(candidate.get("title"), raw_author)]
                        adjustment = calibrated
                        estimate = estimates.get(index)
                        if exclude_candidate_identity:
                            # Rebuild all fitted terms from the remaining history.
                            # The single-book check must agree with rescoring the
                            # same candidate after removing its previous rating.
                            with _single_thread_blas():
                                adjustment = CalibratedReader.fit(current, reader_model)
                                if adjustment is not None:
                                    estimate = float(adjustment.estimates(np.array([index]))[0])
                        if adjustment is not None and estimate is not None:
                            before = reference_signal["points"]
                            reference_signal = {
                                **reference_signal, "v5_points": before,
                                "points": adjustment.combine(before, estimate),
                            }
                elif replay_reference_signals:
                    reference_signal = candidate.get("book_reference")
            has_work = reference_signal is not None and reference_signal["match"] == "work"
            use_interests = not has_work and (words is not None or read_profile.semantic_interests)
            preference_points = 0.0
            preference_reason = ""
            interest_signal = None
            if rating_preferences and n_eff and read_profile.preferences is not None:
                preference_points, preference_reason = read_profile.preferences.adjustment(
                    candidate, rating_values, global_mean, author_indices, excluded_indices,
                    use_interests=use_interests,
                    semantic=read_profile.semantic_interests,
                    stronger_dislike=negative_max > actual_positive_max,
                    exclude_store_labels=reader_interests or exclude_store_labels,
                    repeat_author_scale=history_scale if reader_interests else 0.0,
                    calibrated=calibrated_topics,
                )
                score += preference_points
                if use_interests and interests is not None:
                    interest_signal = interests.signal(
                        candidate, excluded_indices, read_profile, global_mean,
                        caution=read_profile.semantic_interests and negative_max > actual_positive_max,
                        known_author=bool(author_indices),
                    )
                elif use_interests and replay_reference_signals and reader_interests:
                    interest_signal = candidate.get("reader_interest")
                if interest_signal is not None:
                    score += float(interest_signal["points"])
            score += (float(candidate.get("source_weight") or 1) - 1) * 5
            metadata_confidence = _metadata_confidence(candidate)
            # Sparse catalog records produce weak text vectors. Shrink their
            # ranking signal toward a neutral score instead of letting a
            # title-only match dominate the top of discovery.
            score = 50 + metadata_confidence * (score - 50)
            preference_confidence = metadata_confidence
            local_history_through = 9 if short_local_history else short_local_history_through
            neighbor_signal = None
            if short_neighbors and rating_preferences and 2 <= n_eff <= 6:
                if replay_reference_signals:
                    neighbor_signal = candidate.get("neighbor_signal")
                elif (
                    book_reference is not None and reader_model is not None
                    and open_catalog is not None and open_catalog.library is not None
                    and read_profile.history_titles and read_profile.contributor_keys
                ):
                    if neighbor_profile is None:
                        neighbor_profile = ShortNeighbors.fit(read_profile, book_reference, open_catalog)
                    neighbor_signal = neighbor_profile.signal(candidate, excluded_indices)
                if neighbor_signal is not None:
                    identity = _catalog_identity_confidence(candidate) or 0.0
                    score += identity * float(neighbor_signal["points"])
            short_local = (
                local_history_through is not None
                and words is not None
                and not has_work
                and 4 <= n_eff < LOCAL_CONFIDENCE_MIN_RATINGS
                and n_eff <= local_history_through
            )
            if use_interests and (
                short_local or (min_personal_ratings is not None and n_eff >= min_personal_ratings)
            ):
                # Ratings, author, title and subject matches need no synopsis.
                # Keep full text shrinkage for neighbors and source weights.
                direct = preference_points + float((interest_signal or {}).get("points", 0.0))
                preference_confidence = _personal_confidence(
                    metadata_confidence, _catalog_identity_confidence(candidate),
                    direct, n_eff, bool(author_indices),
                )
                score += (preference_confidence - metadata_confidence) * direct
                if short_local and neighbor_signal is None:
                    # Fade this additional evidence as the full local neighborhood develops.
                    fade = min(1.0, (LOCAL_CONFIDENCE_MIN_RATINGS - n_eff) / 4)
                    identity = _catalog_identity_confidence(candidate) or 0.0
                    score += fade * identity * _short_word_confirmation(
                        row_all, rating_values, excluded_indices, author_ratings,
                    )
            if first_local and first_local_history in ("personal", "full") and not has_work:
                direct = preference_points + float((interest_signal or {}).get("points", 0.0))
                preference_confidence = _first_rating_confidence(
                    metadata_confidence, _catalog_identity_confidence(candidate) or 0.0, direct,
                )
                score += (preference_confidence - metadata_confidence) * direct
            reference_points = 0.0
            if reference_signal is not None:
                # For an exact title and author match, a short synopsis does
                # not weaken the identity evidence behind public ratings.
                confidence = metadata_confidence
                if has_work:
                    confidence = max(confidence, _catalog_identity_confidence(candidate) or 0.0)
                reference_points = float(reference_signal["points"]) * confidence
                if first_local and first_local_history == "full":
                    reference_points = _first_reference_points(
                        reference_points, _catalog_identity_confidence(candidate) or 0.0, has_work,
                    )
                score += reference_points
            if (
                short_semantic_history and read_profile.semantic_interests and words is None
                and not has_work and rating_preferences and read_profile.preferences is not None
                and 6 <= n_eff < 25
            ):
                # Preserve the effect of a well-identified book on a short history.
                # Fade out by 25 ratings as familiar authors become more common.
                identity = _catalog_identity_confidence(candidate) or 0.0
                fade = min(1.0, (25 - n_eff) / 10)
                direct = preference_points + float((interest_signal or {}).get("points", 0.0))
                recovered = _personal_confidence(
                    metadata_confidence, identity, direct, n_eff, bool(author_indices), positive_share=0.75,
                )
                preference_confidence = metadata_confidence + fade * (recovered - metadata_confidence)
                score += (preference_confidence - metadata_confidence) * direct
                confirmation = read_profile.preferences.semantic_confirmation(
                    candidate.get("title"), rating_values, author_indices, excluded_indices,
                    stronger_dislike=negative_max > actual_positive_max,
                )
                # Only the author fallback can be present. Preserve its six-point ceiling.
                prior = min(6.0, max(-6.0, 1.5 * reference_points)) - reference_points
                support = identity * min(1.0, n_eff / 10) * fade
                score += support * min(4.0, max(-4.0, confirmation + prior))
                reference_points += support * prior
            # Do not count a second population average for a work that
            # already has its own community estimate.
            catalog_points, catalog_reason = 0.0, ""
            catalog_rating = candidate.get("catalog_rating")
            if (
                rating_preferences and n_eff and isinstance(catalog_rating, Mapping)
                and not has_work
            ):
                catalog_points, catalog_reason = rating_adjustment(catalog_rating)
                score += catalog_points
            era_adjustment = (
                era_fit.adjustment(candidate.get("first_publication_year"))
                if era_fit is not None
                else 0.0
            )
            if era_adjustment:
                # Validate and deploy the same one-decimal baseline scale.
                score = round(max(0.0, min(100.0, score)), 1) + era_adjustment
            score += float(candidate.get("llm_adjustment") or 0.0)
            score = max(0.0, min(100.0, score))
            positive_reasons: list[str] = []
            source_reasons: list[str] = []
            caveat_reasons: list[str] = []

            if any(rating >= POSITIVE_RATING_MIN for rating in author_ratings):
                if any(rating <= NEGATIVE_RATING_MAX for rating in author_ratings):
                    caveat_reasons.append(
                        "This author has mixed ratings in your reading history"
                    )
                else:
                    positive_reasons.append("You rated a book by this author highly")
            elif (
                author_ratings
                and all(rating <= NEGATIVE_RATING_MAX for rating in author_ratings)
                and (author_delta < 0 or (use_interests and preference_points < 0))
            ):
                caveat_reasons.append(
                    "Reduced: you rated a book by this author poorly"
                    if len(author_ratings) == 1
                    else "Reduced: you rated books by this author poorly"
                )

            if preference_reason and abs(preference_confidence * preference_points) >= 0.5:
                if preference_points > 0:
                    positive_reasons.append(preference_reason)
                else:
                    caveat_reasons.append(preference_reason)

            if interest_signal and abs(preference_confidence * interest_signal["points"]) >= 1:
                reasons = positive_reasons if interest_signal["points"] > 0 else caveat_reasons
                reasons.append(interest_explanation(interest_signal))

            if reference_signal is not None and abs(reference_points) >= 1:
                evidence = (
                    "this book" if reference_signal["match"] == "work"
                    else "other books by this author"
                )
                if reference_points > 0:
                    positive_reasons.append(f"Community ratings for {evidence} suggest a closer match")
                else:
                    caveat_reasons.append(f"Reduced: community ratings for {evidence} suggest a weaker match")

            if catalog_points >= 1:
                positive_reasons.append(catalog_reason)
            elif catalog_points <= -1:
                caveat_reasons.append(f"Reduced: {catalog_reason}")

            if has_positives and actual_positive_max > _POSITIVE_EXPLANATION_MIN_SIMILARITY:
                positive_reasons.append(
                    format_positive_read_explanation(
                        positive_titles[positive_nearest_col]
                    )
                )

            if (
                has_negatives
                and negative_max > _NEGATIVE_EXPLANATION_MIN_SIMILARITY
                and (negative_max >= actual_positive_max or score < 50.0)
            ):
                if n_eff > 1 and len(non_negative_history_indices):
                    if not excluded_indices:
                        unmasked_all = row_all
                        non_neg_sims = row_all[non_negative_history_indices]
                    elif excluded_index is not None:
                        unmasked_all = np.concatenate(
                            (row_all[:excluded_index], row_all[excluded_index + 1 :])
                        )
                        if rating_values[excluded_index] > NEGATIVE_RATING_MAX:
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
                    else:
                        keep_mask = np.ones(n_total, dtype=bool)
                        keep_mask[excluded_indices] = False
                        unmasked_all = row_all[keep_mask]
                        kept_non_neg = [
                            int(i)
                            for i in non_negative_history_indices
                            if excluded_index_set is None or int(i) not in excluded_index_set
                        ]
                        non_neg_sims = (
                            row_all[kept_non_neg]
                            if kept_non_neg
                            else np.empty(0, dtype=np.float32)
                        )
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
                    nearest_history_idx = int(
                        negative_history_indices[negative_nearest_col]
                    )
                    nearest_rating = float(rating_values[nearest_history_idx])
                    caveat_reasons.append(
                        format_negative_read_explanation(
                            nearest_rating, negative_titles[negative_nearest_col]
                        )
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

            if candidate.get("llm_predicted_rating") is not None:
                predicted = f"{float(candidate['llm_predicted_rating']):.1f} of 5"
                raw_rating_delta = candidate.get("llm_rating_adjustment")
                if raw_rating_delta is None:
                    raw_rating_delta = candidate.get("llm_adjustment")
                rating_delta = float(raw_rating_delta or 0.0)
                if abs(rating_delta) >= 1e-6:
                    if rating_delta > 0:
                        positive_reasons.append(
                            f"Predicted {predicted} from your reading history"
                        )
                    else:
                        caveat_reasons.append(
                            f"Reduced: predicted {predicted} from your reading history"
                        )
            if candidate.get("llm_save_chance") is not None:
                # The delta is relative to the average; the wording is absolute.
                save_delta = float(candidate.get("llm_save_adjustment") or 0.0)
                chance = float(candidate["llm_save_chance"])
                detail = f"({round(chance)}% chance from past decisions)"
                if save_delta >= 1e-6 and chance >= 50:
                    positive_reasons.append(f"Likely to save {detail}")
                elif save_delta <= -1e-6 and chance < 50:
                    caveat_reasons.append(f"Reduced: unlikely to save {detail}")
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
                    **({"book_reference": reference_signal} if reference_signal is not None else {}),
                    **({"reader_interest": interest_signal} if interest_signal is not None else {}),
                    **({"neighbor_signal": neighbor_signal} if neighbor_signal is not None else {}),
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


def rank_candidates(
    reads: Sequence[dict[str, Any]],
    read_vectors: Sequence[Sequence[float] | None] | Mapping[int, Sequence[float] | None],
    candidates: Sequence[dict[str, Any]],
    candidate_vectors: Sequence[Sequence[float] | None] | Mapping[int, Sequence[float] | None],
    *,
    exclude_candidate_identity: bool = False,
    publication_era: bool = True,
    rating_preferences: bool = True,
    book_reference: BookReference | None = None,
    reader_model: ReaderModel | None = None,
    open_catalog: OpenCatalog | None = None,
    reader_interests: bool = False,
    calibrated_topics: bool = False,
    min_personal_ratings: int | None = None,
    short_semantic_history: bool = False,
    short_local_history: bool = False,
    short_local_history_through: int | None = None,
    read_profile: ReadProfile | None = None,
    exact_words: bool | None = None,
    semantic_interests: bool | None = None,
    skip_missing_vectors: bool = False,
    read_keys: Sequence[tuple[set[tuple[str, ...]], set[tuple[str, ...]]]] | None = None,
    legacy_author_keys: bool = False,
    legacy_read_identity: bool = False,
    era_fit: Any = _UNSET,
) -> list[dict[str, Any]]:
    """Rank candidates using positive/negative neighborhoods and author affinity.

    The returned rows contain the original candidate fields plus ``score`` and
    ``explanation``. Duplicate and variant read identities are deterministically
    reduced to the newest valid completion day (falling back to the lowest read
    id), which keeps repeated imports from overweighting history while
    reflecting updated ratings. ``exclude_candidate_identity`` supports
    leave-one-out scoring for books that are already in the read history.
    """
    needs_era_rows = (
        era_fit is _UNSET and publication_era and not exclude_candidate_identity
    )
    if read_profile is None:
        if not isinstance(read_vectors, Mapping) and len(reads) != len(read_vectors):
            raise ValueError("items and embedding vectors must have equal lengths")
        if read_keys is not None and len(read_keys) != len(reads):
            raise ValueError("reads and precomputed read_keys must have equal lengths")
        if not isinstance(candidate_vectors, Mapping) and len(candidates) != len(
            candidate_vectors
        ):
            raise ValueError("items and embedding vectors must have equal lengths")
        if len(candidates) == 0:
            return []
        profile = prepare_read_profile(
            reads,
            read_vectors,
            retain_full_rows=needs_era_rows,
            exact_words=exact_words if rating_preferences else False,
            semantic_interests=semantic_interests if rating_preferences else False,
            skip_missing_vectors=skip_missing_vectors,
            read_keys=read_keys,
            legacy_author_keys=legacy_author_keys,
            legacy_read_identity=legacy_read_identity,
        )
    else:
        if not isinstance(read_profile, ReadProfile):
            raise TypeError("read_profile must be a ReadProfile instance")
        if (
            len(read_vectors) > 0
            and not isinstance(read_vectors, Mapping)
            and len(reads) != len(read_vectors)
        ):
            raise ValueError("items and embedding vectors must have equal lengths")
        if read_keys is not None and len(reads) > 0 and len(read_keys) != len(reads):
            raise ValueError("reads and precomputed read_keys must have equal lengths")
        profile = read_profile
        if (
            needs_era_rows
            and profile.history_rows is None
            and profile.size > 0
            and any(item.get("first_publication_year") is not None for item in candidates)
        ):
            if len(reads) == 0:
                raise ValueError(
                    "read_profile must retain full rows when publication_era is enabled"
                )
            if isinstance(read_vectors, Mapping) or (
                len(read_vectors) > 0 and len(reads) == len(read_vectors)
            ):
                profile = prepare_read_profile(
                    reads,
                    read_vectors,
                    retain_full_rows=True,
                    exact_words=profile.words is not None,
                    semantic_interests=profile.semantic_interests,
                    skip_missing_vectors=skip_missing_vectors,
                    read_keys=read_keys,
                    legacy_author_keys=profile.legacy_author_keys,
                    legacy_read_identity=profile.legacy_read_identity,
                )
            else:
                profile = rehydrate_read_profile_rows(profile, reads)

    return rank_candidates_with_profile(
        profile,
        candidates,
        candidate_vectors,
        exclude_candidate_identity=exclude_candidate_identity,
        publication_era=publication_era,
        rating_preferences=rating_preferences,
        book_reference=book_reference,
        reader_model=reader_model,
        open_catalog=open_catalog,
        reader_interests=reader_interests,
        calibrated_topics=calibrated_topics,
        min_personal_ratings=min_personal_ratings,
        short_semantic_history=short_semantic_history,
        short_local_history=short_local_history,
        short_local_history_through=short_local_history_through,
        skip_missing_vectors=skip_missing_vectors,
        era_fit=era_fit,
    )
