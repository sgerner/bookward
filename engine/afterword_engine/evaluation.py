"""Offline evaluation for recommendation impressions and ranking quality.

All metrics in this module are read-only calculations over exported rows.  A
missing outcome is censored and is excluded from the metric; it is never
silently converted to a negative label.  The legacy ``ips_*`` names are kept
for API compatibility, but the outputs are descriptive logged-policy metrics:
``confidence / propensity`` is a diagnostic weight, not a universal causal
correction.  Ranking metrics are computed within each recommendation run.
"""

from __future__ import annotations

import json
import math
import random
import sqlite3
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from operator import itemgetter
from pathlib import Path
from typing import Any

from .database import (
    earliest_completion_read_at_map,
    resolve_earliest_read_at,
)
from .dnf_reasons import dnf_event_affects_taste, serialize_dnf_feedback_metadata
from .identity import (
    _isbn_match_keys,
    book_identity,
    book_openlibrary_work_id,
    enrich_candidates_with_quality_identity,
    match_candidates_by_read_id,
    read_metadata_identity_hash,
)
from .run_metadata import (
    DISCOVERY_RUN_STATUSES as _DISCOVERY_RUN_STATUSES,
    is_discovery_exposure_snapshot,
    is_discovery_run_metadata,
)


DEFAULT_K = 20
DEFAULT_BOOTSTRAP_ITERATIONS = 1000
DEFAULT_MIN_PROPENSITY = 0.2
DEFAULT_MINIMUMS = {
    "runs": 20,
    "labeled_impressions": 200,
    "positive_impressions": 20,
    "negative_impressions": 20,
}

HISTORICAL_READ_SOURCES = frozenset(
    {
        "manual_history",
        "goodreads_csv",
        "goodreads_rss",
        "storygraph_csv",
        "bookwyrm_csv",
        "calibre_csv",
        "openlibrary_csv",
        "openreads_csv",
        "librarything_tsv",
        "hardcover_csv",
        "fable_csv",
        "custom_csv",
        "calibre_db",
        "epub_metadata",
        "libby_timeline",
        "bibtex",
        "ris",
    }
)
INACTIVE_CANDIDATE_STATUSES = frozenset({"rejected", "dnf", "hidden", "checked"})

CARD_INSPECTION_KINDS = frozenset({"detail_open", "source_open", "librarr_search"})
EXPLICIT_REJECTION_KINDS = frozenset({"reject", "explicit_feedback"})
INTEREST_KINDS = CARD_INSPECTION_KINDS | EXPLICIT_REJECTION_KINDS
RATING_KINDS = frozenset({"rating_positive", "rating_neutral", "rating_negative"})
UNRATED_COMPLETION_KINDS = frozenset({"completed_unrated", "read"})
READ_COMPLETION_KINDS = UNRATED_COMPLETION_KINDS | RATING_KINDS
NON_COMPLETION_KINDS = frozenset({"dnf"})
COMPLETION_KINDS = READ_COMPLETION_KINDS | NON_COMPLETION_KINDS | EXPLICIT_REJECTION_KINDS
SHORTLIST_INTENT_KINDS = frozenset({
    "explicit_feedback",
    "save",
    "reject",
    "maybe_later",
    "restore",
    "librarr_import",
    "librarr_search",
})
FACET_SIGNAL_KINDS: dict[str, frozenset[str]] = {
    "interest": INTEREST_KINDS,
    "shortlist_intent": SHORTLIST_INTENT_KINDS,
    "completion": COMPLETION_KINDS,
    "enjoyment": RATING_KINDS,
}


def _as_float(value: Any, *, default: float | None = None) -> float | None:
    if value is None:
        return default
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


def _time(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        result = value
    else:
        raw = str(value or "").strip()
        if not raw:
            return None
        try:
            result = datetime.fromisoformat(raw)
        except (TypeError, ValueError):
            try:
                result = parsedate_to_datetime(raw)
            except (TypeError, ValueError, OverflowError):
                try:
                    result = datetime.strptime(raw, "%Y/%m/%d")
                except (TypeError, ValueError):
                    return None
    if result.tzinfo is None:
        result = result.replace(tzinfo=UTC)
    return result.astimezone(UTC)


def _time_sort_key(value: Any) -> tuple[datetime, str]:
    parsed = _time(value)
    return (
        parsed if parsed is not None else datetime.min.replace(tzinfo=UTC),
        str(value or ""),
    )


def _is_at_or_after(value: Any, cutoff: datetime | None) -> bool:
    """Return True when ``cutoff`` is set and ``value`` is missing, unparseable, or ``>= cutoff``."""

    if cutoff is None:
        return False
    parsed = _time(value)
    return parsed is None or parsed >= cutoff


def _row_label(row: Mapping[str, Any]) -> float | None:
    label = _as_float(row.get("label"))
    return label if label is not None and 0 <= label <= 1 else None


def _effective_confidence(
    row: Mapping[str, Any],
    *,
    full_rating_certainty: bool = False,
) -> float | None:
    confidence = _as_float(row.get("confidence"), default=1.0)
    if confidence is None or confidence < 0:
        return None
    if full_rating_certainty and confidence > 0 and row.get("label_kind") in RATING_KINDS:
        return 1.0
    return confidence


def _outcome_priority(item: Mapping[str, Any]) -> int:
    kind = str(item.get("label_kind") or "")
    if kind in RATING_KINDS:
        return 3
    if kind in UNRATED_COMPLETION_KINDS or kind in NON_COMPLETION_KINDS:
        return 2
    if kind in SHORTLIST_INTENT_KINDS and kind not in CARD_INSPECTION_KINDS:
        return 1
    return 0


def _outcome_seq(item: Mapping[str, Any]) -> int:
    raw = item.get("event_id") if item.get("event_id") is not None else item.get("id")
    if raw is None or isinstance(raw, bool):
        return 0
    try:
        return int(raw)
    except (TypeError, ValueError):
        return 0


def _select_primary_outcome(
    outcomes: Iterable[Mapping[str, Any]],
    *,
    full_rating_certainty: bool = False,
) -> Mapping[str, Any] | None:
    candidates = list(outcomes)
    if not candidates:
        return None
    return max(
        candidates,
        key=lambda item: (
            1 if _row_label(item) is not None else 0,
            _outcome_priority(item),
            1 if _time(item.get("attributed_at")) is not None else 0,
            _time_sort_key(item.get("attributed_at"))[0],
            _effective_confidence(item, full_rating_certainty=full_rating_certainty) or 0.0,
            str(item.get("attributed_at") or ""),
            _outcome_seq(item),
        ),
    )


def _project_outcome_row(
    row: Mapping[str, Any],
    outcome: Mapping[str, Any],
    *,
    full_rating_certainty: bool = False,
) -> dict[str, Any]:
    raw_confidence = outcome.get("confidence")
    confidence: Any = 1.0 if raw_confidence is None else raw_confidence
    if full_rating_certainty:
        effective = _effective_confidence(outcome, full_rating_certainty=True)
        if effective is not None:
            confidence = effective
    return {
        **row,
        "label": outcome.get("label"),
        "confidence": confidence,
        "label_kind": outcome.get("label_kind"),
        "attributed_at": outcome.get("attributed_at"),
    }


def _is_explicit_rejection(item: Mapping[str, Any]) -> bool:
    kind = str(item.get("label_kind") or "")
    label = _row_label(item)
    return label is not None and label < 0.5 and kind in EXPLICIT_REJECTION_KINDS


def _resolve_facet_spec(
    allowed_kinds: str | Iterable[str],
) -> tuple[str | None, frozenset[str]]:
    if isinstance(allowed_kinds, str):
        if allowed_kinds not in FACET_SIGNAL_KINDS:
            raise KeyError(f"Unsupported evaluation facet: {allowed_kinds}")
        return allowed_kinds, FACET_SIGNAL_KINDS[allowed_kinds]
    kinds = frozenset(allowed_kinds)
    for name, facet_kinds in FACET_SIGNAL_KINDS.items():
        if kinds == facet_kinds:
            return name, kinds
    return None, kinds


def _matches_facet_outcome(
    outcome: Mapping[str, Any],
    facet_name: str | None,
    allowed_kinds: frozenset[str],
) -> bool:
    kind = str(outcome.get("label_kind") or "")
    label = _row_label(outcome)
    if label is None:
        return False
    if facet_name == "interest":
        return kind in CARD_INSPECTION_KINDS or _is_explicit_rejection(outcome)
    if facet_name == "completion":
        return (
            kind in READ_COMPLETION_KINDS
            or kind in NON_COMPLETION_KINDS
            or _is_explicit_rejection(outcome)
        )
    return kind in allowed_kinds


def _project_facet_outcome_row(
    row: Mapping[str, Any],
    outcome: Mapping[str, Any],
    *,
    facet_name: str | None,
    full_rating_certainty: bool,
) -> dict[str, Any]:
    kind = str(outcome.get("label_kind") or "")
    use_full_certainty = full_rating_certainty or facet_name == "enjoyment" or (
        facet_name == "completion" and kind in RATING_KINDS
    )
    projected = _project_outcome_row(
        row,
        outcome,
        full_rating_certainty=use_full_certainty,
    )
    if facet_name == "interest":
        projected["label"] = 1.0 if kind in CARD_INSPECTION_KINDS else 0.0
    elif facet_name == "completion":
        projected["label"] = 1.0 if kind in READ_COMPLETION_KINDS else 0.0
    return projected


def _facet_rows(
    rows: Iterable[Mapping[str, Any]],
    allowed_kinds: str | Iterable[str],
    *,
    full_rating_certainty: bool = False,
) -> list[dict[str, Any]]:
    facet_name, kinds = _resolve_facet_spec(allowed_kinds)
    effective_certainty = full_rating_certainty or facet_name == "enjoyment"
    projected: list[dict[str, Any]] = []
    for row in rows:
        observed = row.get("observed_outcomes")
        if observed is not None:
            matching = [
                outcome
                for outcome in observed
                if _matches_facet_outcome(outcome, facet_name, kinds)
            ]
            selected = _select_primary_outcome(
                matching,
                full_rating_certainty=effective_certainty,
            )
            if selected is not None:
                projected.append(
                    _project_facet_outcome_row(
                        row,
                        selected,
                        facet_name=facet_name,
                        full_rating_certainty=effective_certainty,
                    )
                )
        elif _matches_facet_outcome(row, facet_name, kinds):
            projected.append(
                _project_facet_outcome_row(
                    row,
                    row,
                    facet_name=facet_name,
                    full_rating_certainty=effective_certainty,
                )
            )
    return projected


def _enjoyment_rows(rows: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return _facet_rows(rows, "enjoyment", full_rating_certainty=True)


def _positive_rank(value: Any) -> int | None:
    """Return a strictly positive integer logged rank, or ``None``."""

    if isinstance(value, bool):
        return None
    number = _as_float(value)
    if number is None or number <= 0 or not number.is_integer():
        return None
    return int(number)


def _run_key(row: Mapping[str, Any]) -> str:
    value = row.get("run_id")
    return str(value) if value is not None else "__missing_run__"


def _row_tie_key(row: Mapping[str, Any]) -> tuple[str, str, str, str]:
    """Make equal logged ranks deterministic without relying on input order."""

    return tuple(
        str(row.get(field, ""))
        for field in ("candidate_id", "impression_id", "event_id", "score")
    )


def _ranked_runs(rows: Iterable[Mapping[str, Any]]) -> dict[str, list[tuple[Mapping[str, Any], int]]]:
    """Group rows by run and sort valid logged slots deterministically."""

    groups: dict[str, list[tuple[Mapping[str, Any], int]]] = defaultdict(list)
    seen: dict[str, dict[tuple[str, str], Mapping[str, Any]]] = defaultdict(dict)
    seen_ranks: dict[str, dict[int, Mapping[str, Any]]] = defaultdict(dict)
    for row in rows:
        rank = _positive_rank(row.get("rank"))
        if rank is not None:
            run_key = _run_key(row)
            candidate_id = row.get("candidate_id")
            impression_id = row.get("impression_id")
            duplicate_keys = []
            if impression_id is not None:
                duplicate_keys.append(("impression", str(impression_id)))
            if candidate_id is not None:
                duplicate_keys.append(("candidate", str(candidate_id)))
            if not duplicate_keys:
                duplicate_keys.append(("row", "|".join(_row_tie_key(row))))
            previous = next(
                (seen[run_key].get(key) for key in duplicate_keys if seen[run_key].get(key) is not None),
                None,
            )
            if previous is not None:
                fingerprint = tuple(
                    str(previous.get(field, ""))
                    for field in ("rank", "score", "propensity", "confidence", "label", "label_kind")
                )
                current_fingerprint = tuple(
                    str(row.get(field, ""))
                    for field in ("rank", "score", "propensity", "confidence", "label", "label_kind")
                )
                if fingerprint != current_fingerprint:
                    raise ValueError("Conflicting duplicate impression in recommendation run")
                continue
            previous_rank = seen_ranks[run_key].get(rank)
            if previous_rank is not None:
                raise ValueError("Duplicate logged rank in recommendation run")
            seen_ranks[run_key][rank] = row
            for key in duplicate_keys:
                seen[run_key][key] = row
            groups[run_key].append((row, rank))
    for values in groups.values():
        values.sort(key=lambda item: (item[1], _row_tie_key(item[0])))
    return groups


def _weighted_item(
    row: Mapping[str, Any],
    *,
    score_key: str,
    min_propensity: float = DEFAULT_MIN_PROPENSITY,
    full_rating_certainty: bool = False,
) -> tuple[float, float, float] | None:
    label = _row_label(row)
    score = _as_float(row.get(score_key))
    propensity = _as_float(row.get("propensity"), default=1.0)
    confidence = _effective_confidence(row, full_rating_certainty=full_rating_certainty)
    if (
        label is None
        or score is None
        or propensity is None
        or confidence is None
        or propensity <= 0
        or propensity > 1
        or min_propensity <= 0
        or min_propensity > 1
    ):
        return None
    clipped_propensity = max(propensity, min_propensity)
    return score, label, confidence / clipped_propensity


def _weighted_rows(
    rows: Iterable[Mapping[str, Any]],
    *,
    score_key: str = "score",
    min_propensity: float = DEFAULT_MIN_PROPENSITY,
    full_rating_certainty: bool = False,
) -> list[tuple[Mapping[str, Any], float, float, float]]:
    """Return ``(row, score, label, weight)`` for usable labeled rows."""

    result = []
    for row in rows:
        item = _weighted_item(
            row,
            score_key=score_key,
            min_propensity=min_propensity,
            full_rating_certainty=full_rating_certainty,
        )
        if item is not None:
            score, label, weight = item
            result.append((row, score, label, weight))
    return result


def ips_auc(
    rows: Iterable[Mapping[str, Any]],
    *,
    score_key: str = "score",
    positive_threshold: float = 0.5,
    min_propensity: float = DEFAULT_MIN_PROPENSITY,
    full_rating_certainty: bool = False,
) -> float | None:
    """Compute pairwise binary IPS AUC with confidence-adjusted propensity weights.

    Labels strictly above ``positive_threshold`` are positives, labels strictly
    below ``positive_threshold`` are negatives, and labels equal to
    ``positive_threshold`` are excluded.
    """

    usable = _weighted_rows(
        rows,
        score_key=score_key,
        min_propensity=min_propensity,
        full_rating_certainty=full_rating_certainty,
    )
    scored: list[tuple[float, bool, float]] = []
    total_pos_weight = 0.0
    total_neg_weight = 0.0
    has_positive = False
    has_negative = False
    for _, score, label, weight in usable:
        if label > positive_threshold:
            has_positive = True
            total_pos_weight += weight
            scored.append((0.0 if score == 0.0 else score, True, weight))
        elif label < positive_threshold:
            has_negative = True
            total_neg_weight += weight
            scored.append((0.0 if score == 0.0 else score, False, weight))
    denominator = total_pos_weight * total_neg_weight
    if not has_positive or not has_negative or denominator <= 0:
        return None
    scored.sort(key=itemgetter(0))
    numerator = 0.0
    cumulative_lower_neg_weight = 0.0
    current_score = scored[0][0]
    pos_group_weight = 0.0
    neg_group_weight = 0.0
    for score, is_positive, weight in scored:
        if score != current_score:
            numerator += (
                pos_group_weight * cumulative_lower_neg_weight
                + 0.5 * pos_group_weight * neg_group_weight
            )
            cumulative_lower_neg_weight += neg_group_weight
            current_score = score
            pos_group_weight = 0.0
            neg_group_weight = 0.0
        if is_positive:
            pos_group_weight += weight
        else:
            neg_group_weight += weight
    numerator += (
        pos_group_weight * cumulative_lower_neg_weight
        + 0.5 * pos_group_weight * neg_group_weight
    )
    return numerator / denominator


def ips_grade_concordance(
    rows: Iterable[Mapping[str, Any]],
    *,
    score_key: str = "score",
    min_propensity: float = DEFAULT_MIN_PROPENSITY,
    full_rating_certainty: bool = False,
) -> float | None:
    """Compute weighted pairwise concordance across all distinct outcome grades."""

    usable = _weighted_rows(
        rows,
        score_key=score_key,
        min_propensity=min_propensity,
        full_rating_certainty=full_rating_certainty,
    )
    if len(usable) < 2:
        return None
    by_score: dict[float, dict[float, float]] = defaultdict(lambda: defaultdict(float))
    for _row, score, label, weight in usable:
        if weight > 0:
            normalized_score = 0.0 if score == 0.0 else score
            by_score[normalized_score][label] += weight
    if not by_score:
        return None
    numerator = 0.0
    denominator = 0.0
    lower_by_label: dict[float, float] = defaultdict(float)
    for score in sorted(by_score):
        items = list(by_score[score].items())
        for index, (label_left, weight_left) in enumerate(items):
            for label_right, weight_right in items[index + 1:]:
                if label_left != label_right:
                    pair_weight = weight_left * weight_right
                    numerator += 0.5 * pair_weight
                    denominator += pair_weight
        for label_current, weight_current in items:
            for label_lower, weight_lower in lower_by_label.items():
                if label_current > label_lower:
                    pair_weight = weight_current * weight_lower
                    numerator += pair_weight
                    denominator += pair_weight
                elif label_lower > label_current:
                    pair_weight = weight_lower * weight_current
                    denominator += pair_weight
        for label_current, weight_current in items:
            lower_by_label[label_current] += weight_current
    return numerator / denominator if denominator > 0 else None


def ips_precision_at_k(
    rows: Iterable[Mapping[str, Any]],
    k: int = DEFAULT_K,
    *,
    score_key: str = "score",
    positive_threshold: float = 0.5,
    min_propensity: float = DEFAULT_MIN_PROPENSITY,
    full_rating_certainty: bool = False,
) -> float | None:
    """Estimate logged top-k precision as a clipped SNIPS macro-average over runs.

    The logged rank is used for the slate position.  Top-k selection happens
    before censoring unlabeled rows, and only runs with an observed label in
    their top-k contribute to the descriptive average.  Neutral reads (``0.5``)
    are non-positive; pass ``full_rating_certainty=True`` (used by the
    ``enjoyment`` projection) to treat all explicit star ratings as certainty
    ``1.0``.
    """

    if k <= 0:
        raise ValueError("k must be positive")
    per_run: list[float] = []
    for values in _ranked_runs(rows).values():
        topk = [(row, rank) for row, rank in values if rank <= k]
        usable = []
        for row, _rank in topk:
            item = _weighted_item(
                row,
                score_key=score_key,
                min_propensity=min_propensity,
                full_rating_certainty=full_rating_certainty,
            )
            if item is not None:
                usable.append(item)
        total_weight = sum(weight for _, _, weight in usable)
        if total_weight > 0:
            normalized = [(label, weight / total_weight) for _, label, weight in usable]
            numerator = sum(norm_weight for label, norm_weight in normalized if label > positive_threshold)
            per_run.append(numerator)
    return sum(per_run) / len(per_run) if per_run else None


def ips_ndcg_at_k(
    rows: Iterable[Mapping[str, Any]],
    k: int = DEFAULT_K,
    *,
    score_key: str = "score",
    positive_threshold: float = 0.5,
    min_propensity: float = DEFAULT_MIN_PROPENSITY,
    full_rating_certainty: bool = False,
) -> float | None:
    """Estimate logged NDCG@k as a macro-average over runs.

    Logged integer ranks determine both the cutoff (``rank <= k``) and the
    logarithmic discount ``1 / log2(rank + 1)``.  Missing outcomes leave their
    slots in place instead of moving a later observed label upward, and
    neutral/negative outcomes (``<= positive_threshold``) receive zero gain.

    Weighting rule: ``_weighted_item`` filters usable positive-weight
    observations (valid label, finite score, ``0 < propensity <= 1``, and
    ``confidence > 0``), and both ``DCG@k`` and ``IDCG@k`` apply unweighted
    intrinsic relevance gains symmetrically so ``IDCG@k`` is computed from the
    observed top-k gains alone and each run's ``DCG@k / IDCG@k`` is guaranteed
    within ``[0, 1]`` without clamping.
    """

    if k <= 0:
        raise ValueError("k must be positive")
    per_run: list[float] = []
    for values in _ranked_runs(rows).values():
        topk = [(row, rank) for row, rank in values if rank <= k]
        observed_topk: list[tuple[int, float]] = []
        for row, rank in topk:
            item = _weighted_item(
                row,
                score_key=score_key,
                min_propensity=min_propensity,
                full_rating_certainty=full_rating_certainty,
            )
            if item is not None:
                _score, label, weight = item
                if weight > 0:
                    gain = label if label > positive_threshold else 0.0
                    observed_topk.append((rank, gain))
        if not observed_topk:
            continue
        dcg = sum(gain / math.log2(rank + 1) for rank, gain in observed_topk)
        ideal_gains = sorted((gain for _rank, gain in observed_topk), reverse=True)
        idcg = sum(
            gain / math.log2(position + 2)
            for position, gain in enumerate(ideal_gains)
        )
        if idcg > 0:
            ratio = dcg / idcg
            if not 0.0 <= ratio <= 1.0:
                raise AssertionError(f"NDCG@k out of [0, 1] bounds: {ratio}")
            per_run.append(ratio)
    return sum(per_run) / len(per_run) if per_run else None


def ips_rank_concordance(
    rows: Iterable[Mapping[str, Any]],
    *,
    score_key: str = "score",
    positive_threshold: float = 0.5,
    min_propensity: float = DEFAULT_MIN_PROPENSITY,
    full_rating_certainty: bool = False,
) -> float | None:
    """Compute within-run pairwise rank concordance as a macro-average over runs.

    Logged slate ``rank`` orders candidates within each discovery run (smaller
    rank means presented earlier), while unlabeled slots remain censored.  This
    measures concordance of the served slate order even when local diversity
    swaps reorder close-scoring candidates without mutating raw scores.
    """

    per_run: list[float] = []
    for values in _ranked_runs(rows).values():
        usable: list[tuple[int, float, float]] = []
        for row, rank in values:
            item = _weighted_item(
                row,
                score_key=score_key,
                min_propensity=min_propensity,
                full_rating_certainty=full_rating_certainty,
            )
            if item is not None:
                _score, label, weight = item
                usable.append((rank, label, weight))
        positives = [
            (rank, weight) for rank, label, weight in usable if label > positive_threshold
        ]
        negatives = [
            (rank, weight) for rank, label, weight in usable if label < positive_threshold
        ]
        denominator = sum(
            left_weight * right_weight
            for _, left_weight in positives
            for _, right_weight in negatives
        )
        if not positives or not negatives or denominator <= 0:
            continue
        numerator = 0.0
        for positive_rank, positive_weight in positives:
            for negative_rank, negative_weight in negatives:
                pair_weight = positive_weight * negative_weight
                if positive_rank < negative_rank:
                    numerator += pair_weight
                elif positive_rank == negative_rank:
                    numerator += pair_weight * 0.5
        per_run.append(numerator / denominator)
    return sum(per_run) / len(per_run) if per_run else None


def _metric_bundle(
    rows: Sequence[Mapping[str, Any]],
    *,
    score_key: str,
    k: int,
    full_rating_certainty: bool = False,
) -> dict[str, Any]:
    usable = _weighted_rows(
        rows,
        score_key=score_key,
        full_rating_certainty=full_rating_certainty,
    )
    labels = [label for _, _, label, _ in usable]
    return {
        "auc": ips_auc(
            rows,
            score_key=score_key,
            full_rating_certainty=full_rating_certainty,
        ),
        "rank_concordance": ips_rank_concordance(
            rows,
            score_key=score_key,
            full_rating_certainty=full_rating_certainty,
        ),
        "grade_concordance": ips_grade_concordance(
            rows,
            score_key=score_key,
            full_rating_certainty=full_rating_certainty,
        ),
        "precision_at_20": ips_precision_at_k(
            rows,
            k,
            score_key=score_key,
            full_rating_certainty=full_rating_certainty,
        ),
        "ndcg_at_20": ips_ndcg_at_k(
            rows,
            k,
            score_key=score_key,
            full_rating_certainty=full_rating_certainty,
        ),
        "impressions": len(rows),
        "labeled_impressions": len(usable),
        "positive_impressions": sum(label > 0.5 for label in labels),
        "neutral_impressions": sum(label == 0.5 for label in labels),
        "negative_impressions": sum(label < 0.5 for label in labels),
        "runs": len({_run_key(row) for row in rows}),
    }


def evaluate_metrics(
    rows: Iterable[Mapping[str, Any]],
    *,
    score_key: str = "score",
    k: int = DEFAULT_K,
    full_rating_certainty: bool = False,
) -> dict[str, Any]:
    """Return IPS metrics and usable sample counts for one score column."""

    values = list(rows)
    return _metric_bundle(
        values,
        score_key=score_key,
        k=k,
        full_rating_certainty=full_rating_certainty,
    )


def cluster_bootstrap(
    rows: Iterable[Mapping[str, Any]],
    *,
    score_key: str = "score",
    metric: str = "auc",
    k: int = DEFAULT_K,
    iterations: int = DEFAULT_BOOTSTRAP_ITERATIONS,
    seed: int = 20260920,
    full_rating_certainty: bool = False,
) -> dict[str, Any]:
    """Bootstrap a metric by resampling complete recommendation runs."""

    values = list(rows)
    clusters: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for row in values:
        clusters[_run_key(row)].append(row)
    extra = {"full_rating_certainty": True} if full_rating_certainty else {}
    metric_fn = {
        "auc": lambda sample: ips_auc(sample, score_key=score_key, **extra),
        "rank_concordance": lambda sample: ips_rank_concordance(sample, score_key=score_key, **extra),
        "grade_concordance": lambda sample: ips_grade_concordance(sample, score_key=score_key, **extra),
        "precision_at_20": lambda sample: ips_precision_at_k(sample, k, score_key=score_key, **extra),
        "ndcg_at_20": lambda sample: ips_ndcg_at_k(sample, k, score_key=score_key, **extra),
    }.get(metric)
    if metric_fn is None:
        raise ValueError(f"Unsupported bootstrap metric: {metric}")
    estimate = metric_fn(values)
    if not clusters or estimate is None or iterations <= 0:
        return {"estimate": estimate, "lower": None, "upper": None, "iterations": 0, "clusters": len(clusters)}
    generator = random.Random(seed)
    cluster_values = list(clusters.values())
    samples: list[float] = []
    for _ in range(int(iterations)):
        sampled = [cluster_values[generator.randrange(len(cluster_values))] for _ in cluster_values]
        # Each draw is a separate run.  Without remapping IDs, repeated draws
        # of one run collapse back into one group inside per-run metrics.
        sampled_rows: list[Mapping[str, Any]] = []
        for replica_index, cluster in enumerate(sampled):
            replica_id = f"__bootstrap_run_{replica_index}"
            for row in cluster:
                copy = dict(row)
                copy["run_id"] = replica_id
                sampled_rows.append(copy)
        metric_value = metric_fn(sampled_rows)
        if metric_value is not None and math.isfinite(metric_value):
            samples.append(metric_value)
    if not samples:
        return {"estimate": estimate, "lower": None, "upper": None, "iterations": 0, "clusters": len(clusters)}
    samples.sort()
    lower_index = max(0, min(len(samples) - 1, int(0.025 * (len(samples) - 1))))
    upper_index = max(0, min(len(samples) - 1, int(0.975 * (len(samples) - 1))))
    return {
        "estimate": estimate,
        "lower": samples[lower_index],
        "upper": samples[upper_index],
        "iterations": len(samples),
        "clusters": len(clusters),
    }


def _parse_cutoff(cutoff: datetime | str | None) -> datetime | None:
    if cutoff is None:
        return None
    if isinstance(cutoff, datetime):
        return _time(cutoff)
    if isinstance(cutoff, str):
        parsed = _time(cutoff)
        if parsed is None:
            raise ValueError(f"Invalid cutoff timestamp: {cutoff!r}")
        return parsed
    raise TypeError(f"Unsupported cutoff type: {type(cutoff).__name__}")


def _parse_read_time(value: Any) -> tuple[datetime | None, bool]:
    if isinstance(value, datetime):
        dt = value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
        return dt, False
    raw = str(value or "").strip()
    if not raw:
        return None, False
    if len(raw) == 10 and ":" not in raw:
        for parser in (
            datetime.fromisoformat,
            lambda text: datetime.strptime(text, "%Y/%m/%d"),
        ):
            try:
                parsed = parser(raw)
                return parsed.replace(tzinfo=UTC), True
            except ValueError:
                continue
    if "/" in raw and ":" not in raw and " " not in raw and "T" not in raw and "t" not in raw:
        try:
            parsed = datetime.strptime(raw, "%Y/%m/%d")
            return parsed.replace(tzinfo=UTC), True
        except ValueError:
            return None, False
    if "-" in raw and ":" not in raw and " " not in raw and "T" not in raw and "t" not in raw:
        try:
            parsed = datetime.strptime(raw, "%Y-%m-%d")
            return parsed.replace(tzinfo=UTC), True
        except ValueError:
            return None, False
    parsed_ts = _time(raw)
    return (parsed_ts, False) if parsed_ts is not None else (None, False)


def _parse_event_metadata(raw: Any) -> dict[str, Any]:
    if isinstance(raw, Mapping):
        return dict(raw)
    if not isinstance(raw, str) or not raw.strip():
        return {}
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return dict(parsed) if isinstance(parsed, Mapping) else {}


def _read_label_from_value(value: Any) -> tuple[float, str, float]:
    rating = _as_float(value)
    if rating is None or rating <= 0 or rating > 5:
        return 0.75, "completed_unrated", 0.4
    if rating >= 4:
        return 1.0, "rating_positive", 1.0
    if 0 < rating <= 2:
        return 0.0, "rating_negative", 1.0
    return 0.5, "rating_neutral", 0.25


def _canonical_prefixed_int(value: Any, prefix: str) -> int | None:
    raw = str(value or "")
    if not raw.startswith(prefix):
        return None
    suffix = raw[len(prefix) :]
    if not suffix:
        return None
    try:
        parsed = int(suffix)
    except (TypeError, ValueError, OverflowError):
        return None
    if parsed < 0 or raw != f"{prefix}{parsed}":
        return None
    return parsed


def _feedback_decision_id(event_key: Any) -> int | None:
    return _canonical_prefixed_int(event_key, "feedback:")


def _undo_target_decision_id(event_key: Any) -> int | None:
    return _canonical_prefixed_int(event_key, "undo-feedback:")


def _is_undo_compensation_event(event: Mapping[str, Any]) -> bool:
    if str(event.get("event_key") or "").startswith("undo-feedback:"):
        return True
    if str(event.get("source") or "").strip().casefold() in {"ui_undo", "api_v1_undo"}:
        return True
    raw_id = event.get("id")
    if raw_id is not None and not isinstance(raw_id, bool):
        try:
            return int(raw_id) < 0
        except (TypeError, ValueError, OverflowError):
            return False
    return False


def _is_decision_undone_at(
    decision_id: int | None,
    undo_by_decision: Mapping[int, Mapping[str, Any]],
    cutoff: datetime | None,
) -> bool:
    if decision_id is None:
        return False
    info = undo_by_decision.get(decision_id)
    if not info or not info.get("undone"):
        return False
    if cutoff is None:
        return True
    undo_dt = _time(info.get("undo_at"))
    if undo_dt is None:
        return True
    return undo_dt < cutoff


def _project_read_verified_work_ids(
    reads: Sequence[Mapping[str, Any]],
    metadata_rows: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    metadata_by_read_id: dict[int, dict[str, Any]] = {}
    for metadata in metadata_rows:
        try:
            metadata_by_read_id[int(metadata["read_id"])] = dict(metadata)
        except (KeyError, TypeError, ValueError, OverflowError):
            continue

    projected: list[dict[str, Any]] = []
    for read in reads:
        item = dict(read)
        try:
            metadata = metadata_by_read_id.get(int(item["id"]))
        except (KeyError, TypeError, ValueError, OverflowError):
            metadata = None
        if metadata is None:
            projected.append(item)
            continue
        if str(metadata.get("identity_hash") or "") != read_metadata_identity_hash(item):
            projected.append(item)
            continue
        if str(metadata.get("identity_provider") or "").strip().casefold() != "openlibrary":
            projected.append(item)
            continue
        work_id = book_openlibrary_work_id(
            {"openlibrary_work_id": metadata.get("verified_work_id") or ""}
        )
        provider_work_id = book_openlibrary_work_id(
            {"openlibrary_work_id": metadata.get("identity_provider_id") or ""}
        )
        if not work_id or work_id != provider_work_id:
            projected.append(item)
            continue
        current_work_id = book_openlibrary_work_id(item)
        if current_work_id and current_work_id != work_id:
            projected.append(item)
            continue
        item.update(
            quality_work_id=work_id,
            quality_provider="openlibrary",
            read_metadata_work_id=work_id,
            read_metadata_identity_provider="openlibrary",
            read_metadata_identity_provider_id=provider_work_id,
            read_metadata_identity_hash=str(metadata["identity_hash"]),
        )
        projected.append(item)
    return projected


def _enrich_candidates_with_quality(
    candidates: Sequence[Mapping[str, Any]],
    quality_rows: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    return enrich_candidates_with_quality_identity(
        candidates,
        quality_rows,
        exclude_quarantined=True,
    )


_UNSET: object = object()


def _effective_read_timing(
    *,
    read_row: Mapping[str, Any] | None,
    event: Mapping[str, Any] | None,
    earliest_read_at: Any = _UNSET,
) -> tuple[datetime | None, bool, Any, str]:
    meta = _parse_event_metadata(event.get("metadata")) if event is not None else {}
    source_name = (
        str(
            (read_row.get("source") if read_row is not None else None)
            or meta.get("read_source")
            or (event.get("source") if event is not None else None)
            or ""
        )
        .strip()
        .casefold()
    )
    if meta.get("historical") is True:
        return None, False, None, source_name
    meta_precision = str(meta.get("time_precision") or "").strip().casefold()

    if read_row is not None:
        effective_raw_read_at = (
            read_row.get("read_at")
            if earliest_read_at is _UNSET
            else earliest_read_at
        )
        read_time, day_precision = _parse_read_time(effective_raw_read_at)
        if read_time is not None:
            completion_raw = effective_raw_read_at
            if meta_precision == "day" or (
                source_name in {"goodreads_csv", "storygraph_csv"}
                and meta_precision != "timestamp"
            ):
                day_precision = True
            return read_time, day_precision, completion_raw, source_name
        if source_name in HISTORICAL_READ_SOURCES or meta_precision == "unknown":
            return None, False, None, source_name
        fallback_raw = read_row.get("created_at") or (
            event.get("occurred_at") if event is not None else None
        )
        read_time, day_precision = _parse_read_time(fallback_raw)
        if read_time is None:
            return None, False, None, source_name
        return read_time, day_precision, fallback_raw, source_name

    if meta_precision == "unknown":
        return None, False, None, source_name
    completion_raw = event.get("occurred_at") if event is not None else None
    read_time, day_precision = _parse_read_time(completion_raw)
    if read_time is None:
        return None, False, None, source_name
    if meta_precision == "day" or (
        source_name in {"goodreads_csv", "storygraph_csv"}
        and meta_precision != "timestamp"
    ):
        day_precision = True
    return read_time, day_precision, completion_raw, source_name


def _impression_precedes_read(
    impression: Mapping[str, Any],
    read_time: datetime,
    day_precision: bool,
    *,
    allow_equal_timestamp: bool = False,
) -> bool:
    served_raw = (
        impression.get("visible_at")
        or impression.get("presented_at")
        or impression.get("exposure_at")
        or impression.get("run_created_at")
    )
    exposure_time, _ = _parse_read_time(served_raw)
    if exposure_time is None:
        return False
    presented_raw = impression.get("presented_at")
    presented_time = _parse_read_time(presented_raw)[0] if presented_raw else None

    if day_precision:
        if exposure_time.date() >= read_time.date():
            return False
        if presented_time is not None and presented_time.date() >= read_time.date():
            return False
        return True

    if allow_equal_timestamp:
        if exposure_time > read_time:
            return False
        if presented_time is not None and presented_time > read_time:
            return False
        return True

    if exposure_time >= read_time:
        return False
    if presented_time is not None and presented_time >= read_time:
        return False
    return True


def _select_preceding_read_impression_id(
    matched_candidates: Sequence[Mapping[str, Any]],
    candidate_impressions_map: Mapping[Any, Sequence[Mapping[str, Any]]],
    *,
    read_row: Mapping[str, Any] | None,
    read_time: datetime,
    day_precision: bool,
    preferred_candidate_id: Any = None,
) -> Any:
    exact_identity = (
        book_identity(read_row.get("title", ""), read_row.get("author", ""))
        if read_row is not None
        else "\x1f"
    )
    read_isbn_keys = _isbn_match_keys(read_row) if read_row is not None else set()

    best_key: tuple[Any, ...] | None = None
    best_imp_id: Any = None
    for cand in matched_candidates:
        cand_id = cand.get("id")
        impressions_for_cand = candidate_impressions_map.get(cand_id, ())
        preceding = [
            imp
            for imp in impressions_for_cand
            if _impression_precedes_read(imp, read_time, day_precision)
        ]
        if not preceding:
            continue
        chosen_imp = max(
            preceding,
            key=lambda imp: (
                _time_sort_key(imp.get("exposure_at"))[0],
                _outcome_seq(imp),
            ),
        )
        exposure_dt = _time_sort_key(chosen_imp.get("exposure_at"))[0]
        cand_num = _outcome_seq(cand)
        rank_key = (
            exposure_dt,
            1
            if exact_identity != "\x1f"
            and book_identity(cand.get("title", ""), cand.get("author", "")) == exact_identity
            else 0,
            1 if bool(read_isbn_keys and (_isbn_match_keys(cand) & read_isbn_keys)) else 0,
            1 if preferred_candidate_id is not None and cand_id == preferred_candidate_id else 0,
            1 if str(cand.get("status") or "") not in INACTIVE_CANDIDATE_STATUSES else 0,
            float(_as_float(cand.get("score"), default=0.0) or 0.0),
            _outcome_seq(chosen_imp),
            -cand_num,
        )
        if best_key is None or rank_key > best_key:
            best_key = rank_key
            best_imp_id = chosen_imp.get("id")
    return best_imp_id


def _resolve_candidate_impression_id(
    candidate_impressions: Sequence[Mapping[str, Any]],
    event: Mapping[str, Any],
    *,
    cutoff: datetime | None,
) -> Any:
    run_id = event.get("run_id")
    if run_id is not None:
        run_str = str(run_id)
        matched = next(
            (imp for imp in candidate_impressions if str(imp.get("run_id")) == run_str),
            None,
        )
        if matched is None:
            return None
        imp_time = _time(matched.get("exposure_at"))
        if cutoff is not None and imp_time is not None and imp_time >= cutoff:
            return None
        return matched.get("id")
    ev_time = _time(event.get("occurred_at"))
    eligible: list[Mapping[str, Any]] = []
    for imp in candidate_impressions:
        imp_time = _time(imp.get("exposure_at"))
        if cutoff is not None:
            if imp_time is None or imp_time >= cutoff:
                continue
        if ev_time is not None and imp_time is not None and imp_time > ev_time:
            continue
        eligible.append(imp)
    if not eligible:
        return None
    chosen = max(
        eligible,
        key=lambda imp: (
            _time_sort_key(imp.get("exposure_at"))[0],
            _outcome_seq(imp),
        ),
    )
    return chosen.get("id")


def _dnf_event_affects_taste(ev: Mapping[str, Any]) -> bool:
    """Return True when a DNF event should count as a negative 0.0 outcome."""
    return dnf_event_affects_taste(ev)


def _reconstruct_impression_outcomes(
    context: Mapping[str, Any],
    cutoff: datetime | None,
) -> list[dict[str, Any]]:
    impression_id = context.get("impression_id")
    undo_by_decision: Mapping[int, Mapping[str, Any]] = context.get("undo_by_decision", {})
    outcomes: list[dict[str, Any]] = []
    shortlist_events = context.get("candidate_shortlist_events", ())

    def has_later_shortlist_event(import_event: Mapping[str, Any]) -> bool:
        import_order = (
            _time_sort_key(import_event.get("occurred_at")),
            abs(_outcome_seq(import_event)),
        )
        for item in shortlist_events:
            ev = item["event"]
            if _is_at_or_after(ev.get("occurred_at"), cutoff):
                continue
            if _is_undo_compensation_event(ev):
                continue
            if _is_decision_undone_at(item.get("decision_id"), undo_by_decision, cutoff):
                continue
            event_order = (
                _time_sort_key(ev.get("occurred_at")),
                abs(_outcome_seq(ev)),
            )
            if event_order > import_order:
                return True
        return False

    for item in context.get("inspection_and_import_events", ()):
        ev = item["event"]
        if _is_at_or_after(ev.get("occurred_at"), cutoff):
            continue
        ev_type = str(ev.get("event_type") or "")
        is_undo = _is_undo_compensation_event(ev)
        if is_undo:
            continue
        if ev_type == "librarr_import" and has_later_shortlist_event(ev):
            continue
        stored = item.get("outcome")
        if stored is not None:
            entry = dict(stored)
            entry["attributed_at"] = ev.get("occurred_at") or stored.get("attributed_at")
            outcomes.append(entry)
        else:
            has_run = ev.get("run_id") is not None
            confidence = (
                (0.7 if has_run else 0.5)
                if ev_type == "librarr_import"
                else (0.5 if has_run else 0.35)
            )
            outcomes.append(
                {
                    "impression_id": impression_id,
                    "event_id": ev.get("id"),
                    "label": 1.0,
                    "label_kind": ev_type,
                    "confidence": confidence,
                    "attributed_at": ev.get("occurred_at"),
                }
            )

    if shortlist_events:
        candidate_impressions = context.get("candidate_impressions", ())
        shortlist_events_for_state = list(shortlist_events)
        shortlist_events_for_state.extend(
            {**item, "decision_id": None}
            for item in context.get("inspection_and_import_events", ())
            if str(item["event"].get("event_type") or "") == "librarr_import"
            and _is_undo_compensation_event(item["event"])
        )
        shortlist_events_for_state.sort(
            key=lambda item: (
                _time_sort_key(item["event"].get("occurred_at"))[0],
                abs(_outcome_seq(item["event"])),
            )
        )
        active_explicit: tuple[Any, dict[str, Any]] | None = None
        for item in shortlist_events_for_state:
            ev = item["event"]
            if _is_at_or_after(ev.get("occurred_at"), cutoff):
                continue
            ev_type = str(ev.get("event_type") or "")
            if _is_undo_compensation_event(ev):
                if ev_type in {"restore", "maybe_later", "librarr_import"}:
                    active_explicit = None
                    continue
                if ev_type not in {"save", "reject"} or active_explicit is not None:
                    continue
                stored = item.get("outcome")
                archived = item.get("archived_outcome")
                target_imp_id = (
                    stored.get("impression_id")
                    if stored is not None and stored.get("impression_id") is not None
                    else _resolve_candidate_impression_id(
                        candidate_impressions,
                        ev,
                        cutoff=cutoff,
                    )
                )
                if target_imp_id is None:
                    continue
                label = 1.0 if ev_type == "save" else 0.0
                confidence = (
                    stored.get("confidence")
                    if stored is not None and stored.get("confidence") is not None
                    else (
                        archived.get("confidence")
                        if archived is not None and archived.get("confidence") is not None
                        else (0.8 if ev.get("run_id") is not None else 0.5)
                    )
                )
                active_explicit = (
                    target_imp_id,
                    {
                        "impression_id": target_imp_id,
                        "event_id": ev.get("id"),
                        "label": label,
                        "label_kind": "explicit_feedback",
                        "confidence": confidence,
                        "attributed_at": ev.get("occurred_at"),
                    },
                )
                continue

            decision_id = item.get("decision_id")
            if _is_decision_undone_at(decision_id, undo_by_decision, cutoff):
                continue

            if ev_type in {"restore", "maybe_later"}:
                active_explicit = None
                continue
            if ev_type not in {"save", "reject"}:
                continue
            stored = item.get("outcome")
            archived = item.get("archived_outcome")
            effective_ev = ev
            if (
                ev.get("run_id") is None
                and archived is not None
                and archived.get("run_id") is not None
            ):
                effective_ev = {**ev, "run_id": archived.get("run_id")}
            if stored is not None and stored.get("impression_id") is not None:
                target_imp_id = stored.get("impression_id")
            else:
                target_imp_id = _resolve_candidate_impression_id(
                    candidate_impressions,
                    effective_ev,
                    cutoff=cutoff,
                )
            if target_imp_id is None:
                active_explicit = None
                continue
            label = 1.0 if ev_type == "save" else 0.0
            confidence = (
                stored.get("confidence")
                if stored is not None and stored.get("confidence") is not None
                else (
                    archived.get("confidence")
                    if archived is not None and archived.get("confidence") is not None
                    else (0.8 if effective_ev.get("run_id") is not None else 0.5)
                )
            )
            label_kind = (
                str(stored.get("label_kind"))
                if stored is not None and stored.get("label_kind")
                else "explicit_feedback"
            )
            active_explicit = (
                target_imp_id,
                {
                    "impression_id": target_imp_id,
                    "event_id": ev.get("id"),
                    "label": label,
                    "label_kind": label_kind,
                    "confidence": confidence,
                    "attributed_at": ev.get("occurred_at")
                    or (stored.get("attributed_at") if stored is not None else None),
                },
            )
        if active_explicit is not None and active_explicit[0] == impression_id:
            outcomes.append(active_explicit[1])

    non_completion_events = context.get("candidate_non_completion_events", ())
    if non_completion_events:
        candidate_impressions = context.get("candidate_impressions", ())
        non_completion_for_state = sorted(
            (*non_completion_events, *shortlist_events),
            key=lambda item: (
                _time_sort_key(item["event"].get("occurred_at"))[0],
                abs(_outcome_seq(item["event"])),
            ),
        )
        active_non_completion: tuple[Any, dict[str, Any]] | None = None
        for item in non_completion_for_state:
            ev = item["event"]
            if _is_at_or_after(ev.get("occurred_at"), cutoff):
                continue
            ev_type = str(ev.get("event_type") or "")
            if _is_undo_compensation_event(ev):
                if ev_type in {"restore", "save", "reject", "maybe_later"}:
                    active_non_completion = None
                    continue
                if ev_type != "dnf":
                    continue
                if not _dnf_event_affects_taste(ev):
                    active_non_completion = None
                    continue
                if active_non_completion is not None:
                    continue
                stored = item.get("outcome")
                archived = item.get("archived_outcome")
                target_imp_id = (
                    stored.get("impression_id")
                    if stored is not None and stored.get("impression_id") is not None
                    else _resolve_candidate_impression_id(
                        candidate_impressions,
                        ev,
                        cutoff=cutoff,
                    )
                )
                if target_imp_id is None:
                    continue
                confidence = (
                    stored.get("confidence")
                    if stored is not None and stored.get("confidence") is not None
                    else (
                        archived.get("confidence")
                        if archived is not None and archived.get("confidence") is not None
                        else (0.8 if ev.get("run_id") is not None else 0.5)
                    )
                )
                active_non_completion = (
                    target_imp_id,
                    {
                        "impression_id": target_imp_id,
                        "event_id": ev.get("id"),
                        "label": 0.0,
                        "label_kind": "dnf",
                        "confidence": confidence,
                        "attributed_at": ev.get("occurred_at"),
                    },
                )
                continue

            decision_id = item.get("decision_id")
            if _is_decision_undone_at(decision_id, undo_by_decision, cutoff):
                continue

            if ev_type in {"restore", "save", "reject", "maybe_later"}:
                active_non_completion = None
                continue
            if ev_type != "dnf":
                continue
            if not _dnf_event_affects_taste(ev):
                active_non_completion = None
                continue

            stored = item.get("outcome")
            archived = item.get("archived_outcome")
            effective_ev = ev
            if (
                ev.get("run_id") is None
                and archived is not None
                and archived.get("run_id") is not None
            ):
                effective_ev = {**ev, "run_id": archived.get("run_id")}
            if stored is not None and stored.get("impression_id") is not None:
                target_imp_id = stored.get("impression_id")
            else:
                target_imp_id = _resolve_candidate_impression_id(
                    candidate_impressions,
                    effective_ev,
                    cutoff=cutoff,
                )
            if target_imp_id is None:
                active_non_completion = None
                continue
            confidence = (
                stored.get("confidence")
                if stored is not None and stored.get("confidence") is not None
                else (
                    archived.get("confidence")
                    if archived is not None and archived.get("confidence") is not None
                    else (0.8 if effective_ev.get("run_id") is not None else 0.5)
                )
            )
            active_non_completion = (
                target_imp_id,
                {
                    "impression_id": target_imp_id,
                    "event_id": ev.get("id"),
                    "label": 0.0,
                    "label_kind": "dnf",
                    "confidence": confidence,
                    "attributed_at": ev.get("occurred_at")
                    or (stored.get("attributed_at") if stored is not None else None),
                },
            )
        if active_non_completion is not None and active_non_completion[0] == impression_id:
            outcomes.append(active_non_completion[1])

    for item in context.get("read_histories", ()):
        completion_at = item.get("completion_at")
        if _is_at_or_after(completion_at, cutoff):
            continue
        ev = item.get("event")
        edits = item.get("edits", ())
        stored = item.get("outcome")
        read_id = item.get("read_id")
        if not edits:
            if stored is not None and stored.get("impression_id") == impression_id:
                entry = dict(stored)
                entry["attributed_at"] = completion_at or stored.get("attributed_at")
                outcomes.append(entry)
            else:
                raw_val = item.get("value")
                label, label_kind, confidence = _read_label_from_value(raw_val)
                outcomes.append(
                    {
                        "impression_id": impression_id,
                        "event_id": ev.get("id") if ev is not None else None,
                        "read_id": read_id,
                        "label": label,
                        "label_kind": label_kind,
                        "confidence": confidence,
                        "attributed_at": completion_at,
                    }
                )
            continue
        edits_before = [
            edit
            for edit in edits
            if not _is_at_or_after(edit.get("occurred_at"), cutoff)
        ]
        if edits_before:
            last_edit = edits_before[-1]
            effective_value = last_edit.get("value")
            effective_at = (
                last_edit.get("occurred_at")
                if effective_value is not None
                else completion_at
            )
        else:
            first_meta = _parse_event_metadata(edits[0].get("metadata"))
            effective_value = first_meta.get("previous_value")
            effective_at = completion_at
        label, label_kind, confidence = _read_label_from_value(effective_value)
        outcomes.append(
            {
                "impression_id": impression_id,
                "event_id": ev.get("id") if ev is not None else None,
                "read_id": read_id,
                "label": label,
                "label_kind": label_kind,
                "confidence": confidence,
                "attributed_at": effective_at,
            }
        )

    for standalone in context.get("standalone_outcomes", ()):
        if not _is_at_or_after(standalone.get("attributed_at"), cutoff):
            outcomes.append(dict(standalone))

    return outcomes


def _censor_row(row: Mapping[str, Any], cutoff: datetime | None) -> dict[str, Any]:
    copy = dict(row)
    event_context = copy.get("_event_context")
    if isinstance(event_context, Mapping) and cutoff is not None:
        kept = _reconstruct_impression_outcomes(event_context, cutoff)
        copy["observed_outcomes"] = kept
        primary = _select_primary_outcome(kept)
        raw_conf = primary.get("confidence") if primary is not None else None
        copy["label"] = primary.get("label") if primary is not None else None
        copy["confidence"] = (1.0 if raw_conf is None else raw_conf) if primary is not None else None
        copy["label_kind"] = primary.get("label_kind") if primary is not None else None
        copy["attributed_at"] = primary.get("attributed_at") if primary is not None else None
        return copy
    has_observed_key = "observed_outcomes" in copy and copy["observed_outcomes"] is not None
    if has_observed_key:
        raw_observed = list(copy["observed_outcomes"])
        kept = [
            dict(item)
            for item in raw_observed
            if not _is_at_or_after(item.get("attributed_at"), cutoff)
        ]
        copy["observed_outcomes"] = kept
        if cutoff is not None and raw_observed:
            primary = _select_primary_outcome(kept)
            raw_conf = primary.get("confidence") if primary is not None else None
            copy["label"] = primary.get("label") if primary is not None else None
            copy["confidence"] = (1.0 if raw_conf is None else raw_conf) if primary is not None else None
            copy["label_kind"] = primary.get("label_kind") if primary is not None else None
            copy["attributed_at"] = primary.get("attributed_at") if primary is not None else None
            return copy
    if cutoff is not None and _is_at_or_after(copy.get("attributed_at"), cutoff):
        copy["label"] = None
        copy["confidence"] = None
        copy["label_kind"] = None
        copy["attributed_at"] = None
    return copy


def temporal_split(
    rows: Iterable[Mapping[str, Any]],
    *,
    train_fraction: float = 0.6,
    validation_fraction: float = 0.2,
) -> dict[str, list[Mapping[str, Any]]]:
    """Split rows chronologically by whole recommendation runs and censor future outcomes.

    A run is the atomic unit, preventing impressions from the same request
    leaking across train, validation, and test.  Each split also censors any
    observed outcome attributed at or after the next split's start timestamp.
    Missing timestamps sort before dated runs and remain deterministic by run id.
    """

    if train_fraction <= 0 or validation_fraction < 0 or train_fraction + validation_fraction >= 1:
        raise ValueError("fractions must satisfy 0 < train and train + validation < 1")
    values = list(rows)
    grouped: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for row in values:
        grouped[_run_key(row)].append(row)

    def group_timestamp(group: Sequence[Mapping[str, Any]]) -> datetime | None:
        dates = [_time(row.get("run_created_at") or row.get("created_at") or row.get("presented_at")) for row in group]
        dated = [date for date in dates if date is not None]
        return min(dated) if dated else None

    def run_time(group: list[Mapping[str, Any]]) -> tuple[datetime, str]:
        timestamp = group_timestamp(group)
        return (
            timestamp if timestamp is not None else datetime.min.replace(tzinfo=UTC),
            str(group[0].get("run_id", "")),
        )

    def split_cutoff(later_groups: Sequence[Sequence[Mapping[str, Any]]]) -> datetime | None:
        dated = [ts for ts in (group_timestamp(group) for group in later_groups) if ts is not None]
        return min(dated) if dated else None

    ordered = sorted(grouped.values(), key=run_time)
    count = len(ordered)
    train_end = min(count, max(1 if count else 0, int(count * train_fraction)))
    validation_end = min(count, max(train_end, int(count * (train_fraction + validation_fraction))))
    train_cutoff = split_cutoff(ordered[train_end:])
    validation_cutoff = split_cutoff(ordered[validation_end:])
    return {
        "train": [_censor_row(row, train_cutoff) for group in ordered[:train_end] for row in group],
        "validation": [_censor_row(row, validation_cutoff) for group in ordered[train_end:validation_end] for row in group],
        "test": [_censor_row(row, None) for group in ordered[validation_end:] for row in group],
    }


def _facet_bundles(
    rows: Iterable[Mapping[str, Any]],
    *,
    score_key: str = "score",
    k: int = DEFAULT_K,
    full_rating_certainty: bool = True,
) -> dict[str, dict[str, Any]]:
    values = list(rows)
    bundles: dict[str, dict[str, Any]] = {}
    for facet_name in FACET_SIGNAL_KINDS:
        facet_certainty = True if facet_name == "enjoyment" else full_rating_certainty
        facet_rows = _facet_rows(
            values,
            facet_name,
            full_rating_certainty=facet_certainty,
        )
        bundles[facet_name] = _metric_bundle(
            facet_rows,
            score_key=score_key,
            k=k,
            full_rating_certainty=facet_certainty,
        )
    return bundles


def signal_diagnostics(
    rows: Iterable[Mapping[str, Any]],
    *,
    score_key: str = "score",
    k: int = DEFAULT_K,
    full_rating_certainty: bool = True,
) -> dict[str, dict[str, Any]]:
    """Report multi-class behavioral facets alongside per-signal sample and IPS metrics."""

    values = list(rows)
    groups: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for row in values:
        observed = row.get("observed_outcomes")
        if not observed:
            if _row_label(row) is None:
                continue
            signal = str(row.get("label_kind") or row.get("signal_type") or "unknown")
            groups[signal].append(
                _project_outcome_row(row, row, full_rating_certainty=full_rating_certainty)
                if row.get("label_kind")
                else dict(row)
            )
            continue
        # Preserve each kind of observed signal without counting repeated
        # events for one impression more than once within that signal.
        by_signal: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
        for outcome in observed:
            if _row_label(outcome) is None:
                continue
            by_signal[str(outcome.get("label_kind") or "unknown")].append(outcome)
        for signal, outcomes in by_signal.items():
            selected = _select_primary_outcome(outcomes, full_rating_certainty=full_rating_certainty)
            if selected is not None:
                groups[signal].append(
                    _project_outcome_row(row, selected, full_rating_certainty=full_rating_certainty)
                )
    diagnostics: dict[str, dict[str, Any]] = {
        signal: _metric_bundle(
            signal_rows,
            score_key=score_key,
            k=k,
            full_rating_certainty=full_rating_certainty,
        )
        for signal, signal_rows in sorted(groups.items())
    }
    diagnostics.update(
        _facet_bundles(
            values,
            score_key=score_key,
            k=k,
            full_rating_certainty=full_rating_certainty,
        )
    )
    diagnostics["explicit_ratings"] = dict(diagnostics["enjoyment"])
    return dict(sorted(diagnostics.items()))


def promotion_gate(
    candidate: Mapping[str, Any],
    champion: Mapping[str, Any],
    *,
    sample: Mapping[str, Any] | None = None,
    minimums: Mapping[str, int] | None = None,
    min_auc_delta: float = 0.01,
    min_precision_delta: float = 0.0,
    min_ndcg_delta: float = 0.01,
) -> dict[str, Any]:
    """Screen metric improvements; this is not authorization to promote a ranker.

    Callers must independently verify held-out provenance, paired uncertainty,
    and cohort regressions before changing serving behavior.
    """

    counts = dict(sample or candidate)
    limits = {**DEFAULT_MINIMUMS, **(minimums or {})}
    reasons: list[str] = []
    for name, minimum in limits.items():
        if int(counts.get(name, 0) or 0) < int(minimum):
            reasons.append(f"{name}<{minimum}")
    deltas: dict[str, float | None] = {}
    for metric in ("auc", "precision_at_20", "ndcg_at_20"):
        candidate_value = _as_float(candidate.get(metric))
        champion_value = _as_float(champion.get(metric))
        deltas[metric] = candidate_value - champion_value if candidate_value is not None and champion_value is not None else None
    thresholds = {"auc": min_auc_delta, "precision_at_20": min_precision_delta, "ndcg_at_20": min_ndcg_delta}
    for metric, minimum in thresholds.items():
        if deltas[metric] is None or not math.isfinite(deltas[metric]) or deltas[metric] < minimum:
            reasons.append(f"{metric}_delta<{minimum}")
    return {"eligible": not reasons, "reasons": reasons, "deltas": deltas, "minimums": limits}


def _read_json_or_sqlite(path: Path) -> dict[str, Any]:
    if path.suffix.lower() == ".json":
        return json.loads(path.read_text())
    uri = path.resolve().as_uri() + "?mode=ro"
    with sqlite3.connect(uri, uri=True) as con:
        con.row_factory = sqlite3.Row
        tables = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        def fetch(table: str, query: str | None = None) -> list[dict[str, Any]]:
            if table not in tables:
                return []
            sql = query if query is not None else f"SELECT * FROM {table}"
            return [dict(row) for row in con.execute(sql)]

        result = {
            table: fetch(table)
            for table in (
                "recommendation_runs",
                "recommendation_impressions",
                "recommendation_outcomes",
            )
        }
        optional_queries = {
            "recommendation_evidence_exposures": (
                "SELECT run_id,candidate_id,candidate_snapshot_json "
                "FROM recommendation_evidence_exposures"
            ),
            "recommendation_events": "SELECT * FROM recommendation_events",
            "feedback": "SELECT * FROM feedback",
            "reads": "SELECT * FROM reads",
            "read_completions": "SELECT * FROM read_completions",
            "read_metadata": (
                "SELECT read_id,verified_work_id,identity_provider,identity_provider_id,identity_hash "
                "FROM read_metadata WHERE verified_work_id!=''"
            ),
            "candidates": (
                "SELECT id,title,author,source_url,status,score,isbn13,isbn10 "
                "FROM candidates"
            ),
            "candidate_quality": "SELECT * FROM candidate_quality",
            "recommendation_evidence_events": (
                "SELECT id,event_key,revision,run_id,candidate_id,event_type,value,source,occurred_at,archived_at "
                "FROM recommendation_evidence_events"
            ),
            "recommendation_evidence_outcomes": (
                "SELECT id,run_id,event_key,event_revision,candidate_id,rank,score,propensity,"
                "presented_at,visible_at,label,label_kind,confidence,attributed_at "
                "FROM recommendation_evidence_outcomes"
            ),
        }
        for table, sql in optional_queries.items():
            if table in tables:
                result[table] = fetch(table, sql)
        return result


def _is_discovery_run(run: Mapping[str, Any]) -> bool:
    direct_status = run.get("status")
    if direct_status is not None and (
        not isinstance(direct_status, str)
        or direct_status.strip() not in _DISCOVERY_RUN_STATUSES
    ):
        return False
    return is_discovery_run_metadata(run.get("metadata"))


def load_rows(
    source: str | Path | Mapping[str, Any],
    *,
    cutoff: datetime | str | None = None,
) -> list[dict[str, Any]]:
    """Load joined discovery recommendation impressions and observed outcomes."""

    cutoff_dt = _parse_cutoff(cutoff)
    data = dict(source) if isinstance(source, Mapping) else _read_json_or_sqlite(Path(source))
    runs = {str(row["id"]): row for row in data.get("recommendation_runs", [])}
    excluded_run_ids = {
        run_id for run_id, row in runs.items() if not _is_discovery_run(row)
    }
    excluded_exposures = {
        (str(row.get("run_id")), str(row.get("candidate_id")))
        for row in data.get("recommendation_evidence_exposures", [])
        if not is_discovery_exposure_snapshot(row.get("candidate_snapshot_json"))
    }
    impressions = [
        impression
        for impression in data.get("recommendation_impressions", [])
        if str(impression.get("run_id")) not in excluded_run_ids
        and (str(impression.get("run_id")), str(impression.get("candidate_id")))
        not in excluded_exposures
        and is_discovery_exposure_snapshot(impression.get("candidate_snapshot_json"))
    ]
    outcomes_by_impression: dict[Any, list[Mapping[str, Any]]] = defaultdict(list)
    outcomes_by_event_id: dict[Any, list[Mapping[str, Any]]] = defaultdict(list)
    for outcome in data.get("recommendation_outcomes", []):
        imp_id = outcome.get("impression_id")
        outcomes_by_impression[imp_id].append(outcome)
        ev_id = outcome.get("event_id")
        if ev_id is not None:
            outcomes_by_event_id[ev_id].append(outcome)

    raw_events = data.get("recommendation_events")
    raw_feedback = data.get("feedback")
    raw_reads = data.get("reads")
    if raw_events is None and raw_feedback is None and raw_reads is None:
        values: list[dict[str, Any]] = []
        for impression in impressions:
            run = runs.get(str(impression.get("run_id")), {})
            run_or_presented = run.get("created_at") or impression.get("presented_at")
            if cutoff_dt is not None and run_or_presented is not None and _is_at_or_after(run_or_presented, cutoff_dt):
                continue
            candidates = outcomes_by_impression.get(impression.get("id"), [])
            outcome = _select_primary_outcome(candidates)
            raw_confidence = outcome.get("confidence") if outcome is not None else None
            built = {
                "run_id": impression.get("run_id"),
                "run_created_at": run.get("created_at"),
                "created_at": run.get("created_at"),
                "presented_at": impression.get("presented_at"),
                "impression_id": impression.get("id"),
                "candidate_id": impression.get("candidate_id"),
                "rank": impression.get("rank"),
                "score": impression.get("score"),
                "propensity": impression.get("propensity", 1.0),
                "label": outcome.get("label") if outcome else None,
                "confidence": (1.0 if raw_confidence is None else raw_confidence) if outcome else None,
                "label_kind": outcome.get("label_kind") if outcome else None,
                "attributed_at": outcome.get("attributed_at") if outcome else None,
                "observed_outcomes": [dict(item) for item in candidates],
            }
            values.append(_censor_row(built, cutoff_dt) if cutoff_dt is not None else built)
        return values

    impressions_by_id: dict[Any, dict[str, Any]] = {}
    impression_by_run_candidate: dict[tuple[str, Any], dict[str, Any]] = {}
    candidate_impressions_map: dict[Any, list[dict[str, Any]]] = defaultdict(list)
    for impression in impressions:
        run = runs.get(str(impression.get("run_id")), {})
        cand_id = impression.get("candidate_id")
        imp_record = {
            "id": impression.get("id"),
            "run_id": impression.get("run_id"),
            "candidate_id": cand_id,
            "presented_at": impression.get("presented_at"),
            "visible_at": impression.get("visible_at"),
            "run_created_at": run.get("created_at"),
            "exposure_at": (
                impression.get("visible_at")
                or impression.get("presented_at")
                or run.get("created_at")
            ),
        }
        impressions_by_id[impression.get("id")] = imp_record
        if impression.get("run_id") is not None:
            impression_by_run_candidate[(str(impression.get("run_id")), cand_id)] = imp_record
        candidate_impressions_map[cand_id].append(imp_record)

    enriched_candidates = _enrich_candidates_with_quality(
        data.get("candidates", ()),
        data.get("candidate_quality", ()),
    )
    candidates_by_id: dict[Any, dict[str, Any]] = {
        cand.get("id"): cand for cand in enriched_candidates
    }

    non_demo_reads = [
        dict(r)
        for r in (raw_reads or ())
        if str(r.get("source") or "").strip().casefold() != "demo"
    ]
    projected_reads = _project_read_verified_work_ids(
        non_demo_reads,
        data.get("read_metadata", ()),
    )
    reads_by_id: dict[int, dict[str, Any]] = {}
    for r in projected_reads:
        try:
            reads_by_id[int(r["id"])] = r
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
    earliest_read_at_by_id = earliest_completion_read_at_map(
        data.get("read_completions", ())
    )
    matches_by_read_id = match_candidates_by_read_id(
        projected_reads,
        enriched_candidates,
    )

    archived_read_events_by_key: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for rev in data.get("recommendation_evidence_events", ()):
        if str(rev.get("event_type") or "") == "read" and rev.get("event_key"):
            archived_read_events_by_key[str(rev["event_key"])].append(dict(rev))
    for revs in archived_read_events_by_key.values():
        revs.sort(key=lambda r: (_outcome_seq({"id": r.get("revision")}), _outcome_seq(r)))

    archived_outcomes_by_key_rev: dict[tuple[str, int], dict[str, Any]] = {}
    archived_explicit_by_event_key: dict[str, dict[str, Any]] = {}
    archived_dnf_by_event_key: dict[str, dict[str, Any]] = {}
    for arch_out in data.get("recommendation_evidence_outcomes", ()):
        ev_key = str(arch_out.get("event_key") or "")
        if not ev_key:
            continue
        rev_num = _outcome_seq({"id": arch_out.get("event_revision")})
        archived_outcomes_by_key_rev[(ev_key, rev_num)] = dict(arch_out)
        arch_kind = str(arch_out.get("label_kind") or "")
        if arch_kind == "explicit_feedback":
            prev_arch = archived_explicit_by_event_key.get(ev_key)
            if prev_arch is None or (
                _outcome_seq({"id": arch_out.get("event_revision")}),
                _outcome_seq(arch_out),
            ) >= (
                _outcome_seq({"id": prev_arch.get("event_revision")}),
                _outcome_seq(prev_arch),
            ):
                archived_explicit_by_event_key[ev_key] = dict(arch_out)
        elif arch_kind == "dnf":
            prev_arch = archived_dnf_by_event_key.get(ev_key)
            if prev_arch is None or (
                _outcome_seq({"id": arch_out.get("event_revision")}),
                _outcome_seq(arch_out),
            ) >= (
                _outcome_seq({"id": prev_arch.get("event_revision")}),
                _outcome_seq(prev_arch),
            ):
                archived_dnf_by_event_key[ev_key] = dict(arch_out)

    undo_by_decision: dict[int, dict[str, Any]] = {}
    feedback_rows_by_id: dict[int, dict[str, Any]] = {}
    for fb in raw_feedback or ():
        try:
            fb_id = int(fb["id"])
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        fb_dict = dict(fb)
        feedback_rows_by_id[fb_id] = fb_dict
        undone_raw = str(fb_dict.get("undone_at") or "").strip()
        if undone_raw:
            undo_by_decision[fb_id] = {"undone": True, "undo_at": undone_raw}

    seen_feedback_ids: set[int] = set()
    event_dicts = [dict(item) for item in (raw_events or ())]
    for ev in event_dicts:
        fb_id = _feedback_decision_id(ev.get("event_key"))
        if fb_id is not None:
            seen_feedback_ids.add(fb_id)
        undo_target = _undo_target_decision_id(ev.get("event_key"))
        if undo_target is not None:
            undo_at = ev.get("occurred_at") or undo_by_decision.get(undo_target, {}).get("undo_at")
            undo_by_decision[undo_target] = {"undone": True, "undo_at": undo_at}

    for fb_id, fb_dict in feedback_rows_by_id.items():
        action = str(fb_dict.get("action") or "")
        if fb_id not in seen_feedback_ids and action in {"save", "reject", "maybe_later", "dnf", "restore"}:
            fb_metadata = (
                serialize_dnf_feedback_metadata(
                    fb_dict.get("dnf_reason"),
                    fb_dict.get("affects_taste"),
                )
                if action == "dnf"
                else None
            )
            event_dicts.append(
                {
                    "id": 1_000_000_000 + fb_id,
                    "event_key": f"feedback:{fb_id}",
                    "run_id": None,
                    "candidate_id": fb_dict.get("candidate_id"),
                    "event_type": action,
                    "value": None,
                    "source": "feedback_table",
                    "occurred_at": fb_dict.get("created_at"),
                    "metadata": fb_metadata,
                }
            )

    ordered_events = sorted(
        event_dicts,
        key=lambda ev: (
            _time_sort_key(ev.get("occurred_at"))[0],
            abs(_outcome_seq(ev)),
        ),
    )

    inspection_and_import_by_imp: dict[Any, list[dict[str, Any]]] = defaultdict(list)
    primary_import_times_by_cand: dict[Any, list[Any]] = defaultdict(list)
    shortlist_events_by_cand: dict[Any, list[dict[str, Any]]] = defaultdict(list)
    non_completion_events_by_cand: dict[Any, list[dict[str, Any]]] = defaultdict(list)
    read_events_by_id: dict[Any, dict[str, Any]] = {}
    read_events_by_read_id: dict[int, list[dict[str, Any]]] = defaultdict(list)
    rating_edits_raw: list[dict[str, Any]] = []
    handled_event_ids: set[Any] = set()
    handled_read_ids: set[int] = set()

    for ev in ordered_events:
        ev_id = ev.get("id")
        ev_type = str(ev.get("event_type") or "")
        cand_id = ev.get("candidate_id")
        linked_outcomes = outcomes_by_event_id.get(ev_id, []) if ev_id is not None else []

        if ev_type in {"detail_open", "source_open", "librarr_search", "librarr_import"}:
            if ev_id is not None:
                handled_event_ids.add(ev_id)
            if ev_type == "librarr_import" and not _is_undo_compensation_event(ev):
                primary_import_times_by_cand[cand_id].append(ev.get("occurred_at"))
            if linked_outcomes:
                for stored in linked_outcomes:
                    inspection_and_import_by_imp[stored.get("impression_id")].append(
                        {"event": ev, "outcome": dict(stored)}
                    )
            else:
                target_imp_id = _resolve_candidate_impression_id(
                    candidate_impressions_map.get(cand_id, ()),
                    ev,
                    cutoff=None,
                )
                if target_imp_id is not None:
                    inspection_and_import_by_imp[target_imp_id].append(
                        {"event": ev, "outcome": None}
                    )
        elif ev_type in {"save", "reject", "maybe_later", "restore"}:
            if ev_id is not None:
                handled_event_ids.add(ev_id)
            stored = dict(linked_outcomes[-1]) if linked_outcomes else None
            ev_key = str(ev.get("event_key") or "")
            shortlist_events_by_cand[cand_id].append(
                {
                    "event": ev,
                    "outcome": stored,
                    "archived_outcome": archived_explicit_by_event_key.get(ev_key),
                    "decision_id": _feedback_decision_id(ev_key),
                }
            )
        elif ev_type == "dnf":
            if ev_id is not None:
                handled_event_ids.add(ev_id)
            stored = dict(linked_outcomes[-1]) if linked_outcomes else None
            ev_key = str(ev.get("event_key") or "")
            non_completion_events_by_cand[cand_id].append(
                {
                    "event": ev,
                    "outcome": stored,
                    "archived_outcome": archived_dnf_by_event_key.get(ev_key),
                    "decision_id": _feedback_decision_id(ev_key),
                }
            )
        elif ev_type == "read":
            if ev_id is not None:
                handled_event_ids.add(ev_id)
            stored = dict(linked_outcomes[-1]) if linked_outcomes else None
            parts = str(ev.get("event_key") or "").split(":")
            parsed_read_id: int | None = None
            if len(parts) in {2, 3} and parts[0] == "read" and parts[1].isdigit():
                parsed_read_id = int(parts[1])
            elif len(parts) == 3 and parts[0] == "manual-read" and parts[2].isdigit():
                parsed_read_id = int(parts[2])
            elif stored is not None and stored.get("read_id") is not None:
                try:
                    parsed_read_id = int(stored["read_id"])
                except (TypeError, ValueError):
                    parsed_read_id = None
            if parsed_read_id is not None:
                handled_read_ids.add(parsed_read_id)
            read_row = reads_by_id.get(parsed_read_id) if parsed_read_id is not None else None
            read_time, day_precision, completion_raw, source_name = _effective_read_timing(
                read_row=read_row,
                event=ev,
                earliest_read_at=(
                    resolve_earliest_read_at(read_row, earliest_read_at_by_id)
                    if read_row is not None
                    else _UNSET
                ),
            )

            target_imp_id = None
            if read_time is not None:
                allow_equal_ts = (
                    read_row is None
                    and stored is not None
                    and not day_precision
                    and source_name not in HISTORICAL_READ_SOURCES
                )
                linked_imp: dict[str, Any] | None = None
                if stored is not None and stored.get("impression_id") is not None:
                    linked_imp = impressions_by_id.get(stored.get("impression_id"))
                elif ev.get("run_id") is not None:
                    linked_imp = impression_by_run_candidate.get((str(ev.get("run_id")), cand_id))
                if linked_imp is not None and _impression_precedes_read(
                    linked_imp,
                    read_time,
                    day_precision,
                    allow_equal_timestamp=allow_equal_ts,
                ):
                    target_imp_id = linked_imp.get("id")
                else:
                    matched_cands: list[Mapping[str, Any]] = []
                    seen_cids: set[Any] = set()
                    if parsed_read_id is not None:
                        for mc in matches_by_read_id.get(parsed_read_id, ()):
                            seen_cids.add(mc.get("id"))
                            matched_cands.append(mc)
                    if cand_id is not None and cand_id not in seen_cids:
                        matched_cands.append(candidates_by_id.get(cand_id, {"id": cand_id}))
                    target_imp_id = _select_preceding_read_impression_id(
                        matched_cands,
                        candidate_impressions_map,
                        read_row=read_row,
                        read_time=read_time,
                        day_precision=day_precision,
                        preferred_candidate_id=cand_id,
                    )

            ev_key = str(ev.get("event_key") or "")
            evidence_revs = archived_read_events_by_key.get(ev_key, [])
            derived_edits: list[dict[str, Any]] = []
            if len(evidence_revs) >= 2:
                prev_val = evidence_revs[0].get("value")
                for rev in evidence_revs[1:]:
                    cur_val = rev.get("value")
                    if _as_float(prev_val) != _as_float(cur_val):
                        rev_num = _outcome_seq({"id": rev.get("revision")})
                        out_rev = archived_outcomes_by_key_rev.get((ev_key, rev_num))
                        edit_ts = (
                            (out_rev.get("attributed_at") if out_rev is not None else None)
                            or rev.get("archived_at")
                            or rev.get("occurred_at")
                        )
                        derived_edits.append(
                            {
                                "value": cur_val,
                                "occurred_at": edit_ts,
                                "metadata": {"previous_value": prev_val},
                            }
                        )
                        prev_val = cur_val
            elif not evidence_revs:
                meta = _parse_event_metadata(ev.get("metadata"))
                rated_at = str(meta.get("rated_at") or "").strip()
                if (
                    rated_at
                    and ev.get("value") is not None
                    and completion_raw is not None
                    and (_time(rated_at) or datetime.min.replace(tzinfo=UTC))
                    > (_time(completion_raw) or datetime.min.replace(tzinfo=UTC))
                ):
                    derived_edits.append(
                        {
                            "value": ev.get("value"),
                            "occurred_at": rated_at,
                            "metadata": {"previous_value": meta.get("previous_value")},
                        }
                    )

            record = {
                "event": ev,
                "outcome": stored if stored is not None and stored.get("impression_id") == target_imp_id else None,
                "impression_id": target_imp_id,
                "read_id": parsed_read_id,
                "completion_at": completion_raw,
                "value": ev.get("value") if ev.get("value") is not None or read_row is None else read_row.get("rating"),
                "edits": derived_edits,
                "_has_explicit_edits": False,
            }
            if ev_id is not None:
                read_events_by_id[ev_id] = record
            if parsed_read_id is not None:
                read_events_by_read_id[parsed_read_id].append(record)
        elif ev_type == "read_rating_edit":
            if ev_id is not None:
                handled_event_ids.add(ev_id)
            rating_edits_raw.append(ev)

    for edit in rating_edits_raw:
        meta = _parse_event_metadata(edit.get("metadata"))
        parent_id = meta.get("read_event_id")
        parent_record = read_events_by_id.get(parent_id)
        if parent_record is None and meta.get("read_id") is not None:
            try:
                candidates_for_read = read_events_by_read_id.get(int(meta["read_id"]), [])
            except (TypeError, ValueError):
                candidates_for_read = []
            if candidates_for_read:
                parent_record = candidates_for_read[-1]
        if parent_record is not None:
            if not parent_record["_has_explicit_edits"]:
                parent_record["edits"] = []
                parent_record["_has_explicit_edits"] = True
            parent_record["edits"].append(edit)

    read_histories_by_imp: dict[Any, list[dict[str, Any]]] = defaultdict(list)
    for record in read_events_by_id.values():
        if record["impression_id"] is not None:
            read_histories_by_imp[record["impression_id"]].append(record)

    for read_id, read_row in reads_by_id.items():
        if read_id in handled_read_ids:
            continue
        handled_read_ids.add(read_id)
        read_time, day_precision, completion_raw, _source_name = _effective_read_timing(
            read_row=read_row,
            event=None,
            earliest_read_at=resolve_earliest_read_at(
                read_row, earliest_read_at_by_id
            ),
        )
        if read_time is None:
            continue
        matched_cands = matches_by_read_id.get(read_id, ())
        if not matched_cands:
            continue
        target_imp_id = _select_preceding_read_impression_id(
            matched_cands,
            candidate_impressions_map,
            read_row=read_row,
            read_time=read_time,
            day_precision=day_precision,
        )
        if target_imp_id is not None:
            read_histories_by_imp[target_imp_id].append(
                {
                    "event": None,
                    "outcome": None,
                    "impression_id": target_imp_id,
                    "read_id": read_id,
                    "completion_at": completion_raw,
                    "value": read_row.get("rating"),
                    "edits": [],
                }
            )

    values = []
    for impression in impressions:
        imp_id = impression.get("id")
        cand_id = impression.get("candidate_id")
        run = runs.get(str(impression.get("run_id")), {})
        run_or_presented = run.get("created_at") or impression.get("presented_at")
        if cutoff_dt is not None and run_or_presented is not None and _is_at_or_after(run_or_presented, cutoff_dt):
            continue
        has_shortlist_events = bool(shortlist_events_by_cand.get(cand_id))
        has_non_completion_events = bool(non_completion_events_by_cand.get(cand_id))

        def _is_handled_read_outcome(item: Mapping[str, Any]) -> bool:
            raw_rid = item.get("read_id")
            if raw_rid is None or isinstance(raw_rid, bool):
                return False
            try:
                return int(raw_rid) in handled_read_ids
            except (TypeError, ValueError, OverflowError):
                return False

        standalone_outcomes = [
            dict(item)
            for item in outcomes_by_impression.get(imp_id, ())
            if (item.get("event_id") is None or item.get("event_id") not in handled_event_ids)
            and not _is_handled_read_outcome(item)
            and not (
                has_shortlist_events
                and str(item.get("label_kind") or "") in {"explicit_feedback", "save", "reject"}
            )
            and not (
                has_non_completion_events
                and str(item.get("label_kind") or "") in NON_COMPLETION_KINDS
            )
        ]
        event_context = {
            "impression_id": imp_id,
            "candidate_impressions": candidate_impressions_map.get(cand_id, []),
            "inspection_and_import_events": inspection_and_import_by_imp.get(imp_id, []),
            "candidate_primary_import_times": primary_import_times_by_cand.get(cand_id, []),
            "candidate_shortlist_events": shortlist_events_by_cand.get(cand_id, []),
            "candidate_non_completion_events": non_completion_events_by_cand.get(cand_id, []),
            "undo_by_decision": undo_by_decision,
            "read_histories": [
                {
                    "event": item["event"],
                    "outcome": item["outcome"],
                    "read_id": item["read_id"],
                    "completion_at": item["completion_at"],
                    "value": item["value"],
                    "edits": list(item["edits"]),
                }
                for item in read_histories_by_imp.get(imp_id, ())
            ],
            "standalone_outcomes": standalone_outcomes,
        }
        reconstructed = _reconstruct_impression_outcomes(event_context, cutoff=cutoff_dt)
        outcome = _select_primary_outcome(reconstructed)
        raw_confidence = outcome.get("confidence") if outcome is not None else None
        values.append({
            "run_id": impression.get("run_id"),
            "run_created_at": run.get("created_at"),
            "created_at": run.get("created_at"),
            "presented_at": impression.get("presented_at"),
            "impression_id": imp_id,
            "candidate_id": cand_id,
            "rank": impression.get("rank"),
            "score": impression.get("score"),
            "propensity": impression.get("propensity", 1.0),
            "label": outcome.get("label") if outcome else None,
            "confidence": (1.0 if raw_confidence is None else raw_confidence) if outcome else None,
            "label_kind": outcome.get("label_kind") if outcome else None,
            "attributed_at": outcome.get("attributed_at") if outcome else None,
            "observed_outcomes": reconstructed,
            "_event_context": event_context,
        })
    return values


def build_report(
    rows: Iterable[Mapping[str, Any]],
    *,
    k: int = DEFAULT_K,
    bootstrap_iterations: int = DEFAULT_BOOTSTRAP_ITERATIONS,
    bootstrap_seed: int = 20260920,
    minimums: Mapping[str, int] | None = None,
) -> dict[str, Any]:
    """Build a JSON-serializable ranking-quality report."""

    values = list(rows)
    splits = temporal_split(values)
    sample_bundle = _metric_bundle(values, score_key="score", k=k)
    sample_bundle["facets"] = _facet_bundles(values, score_key="score", k=k)
    diagnostics = signal_diagnostics(values, score_key="score", k=k)
    report: dict[str, Any] = {
        "protocol": "temporal run split 60/20/20 with fail-closed cutoff outcome censoring; clipped propensity weighting for AUC and precision@k; unweighted gain-only NDCG@k; run-macro top-k metrics; cluster bootstrap by run",
        "sample": sample_bundle,
        "splits": {},
        "signal_diagnostics": diagnostics,
        "enjoyment": dict(diagnostics["enjoyment"]),
        "metric_scope": "Logged-policy metrics mix observed intent and outcomes; enjoyment uses explicit ratings only. Neither authorizes serving promotion.",
        "minimums": {**DEFAULT_MINIMUMS, **(minimums or {})},
    }
    for split_name, split_rows in splits.items():
        champion = evaluate_metrics(split_rows, score_key="score", k=k)
        champion["auc_bootstrap"] = cluster_bootstrap(
            split_rows,
            score_key="score",
            metric="auc",
            k=k,
            iterations=bootstrap_iterations,
            seed=bootstrap_seed,
        )
        champion["rank_concordance_bootstrap"] = cluster_bootstrap(
            split_rows,
            score_key="score",
            metric="rank_concordance",
            k=k,
            iterations=bootstrap_iterations,
            seed=bootstrap_seed,
        )
        split_diagnostics = signal_diagnostics(split_rows, score_key="score", k=k)
        report["splits"][split_name] = {
            "champion": champion,
            "facets": {
                facet_name: dict(split_diagnostics[facet_name])
                for facet_name in FACET_SIGNAL_KINDS
            },
            "signal_diagnostics": split_diagnostics,
        }
    return report
