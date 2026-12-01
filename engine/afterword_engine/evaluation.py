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
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from operator import itemgetter
from pathlib import Path
from typing import Any


DEFAULT_K = 20
DEFAULT_BOOTSTRAP_ITERATIONS = 1000
DEFAULT_MIN_PROPENSITY = 0.2
DEFAULT_MINIMUMS = {
    "runs": 20,
    "labeled_impressions": 200,
    "positive_impressions": 20,
    "negative_impressions": 20,
}

CARD_INSPECTION_KINDS = frozenset({"detail_open", "source_open", "librarr_search"})
EXPLICIT_REJECTION_KINDS = frozenset({"reject", "explicit_feedback"})
INTEREST_KINDS = CARD_INSPECTION_KINDS | EXPLICIT_REJECTION_KINDS
RATING_KINDS = frozenset({"rating_positive", "rating_neutral", "rating_negative"})
UNRATED_COMPLETION_KINDS = frozenset({"completed_unrated", "read"})
READ_COMPLETION_KINDS = UNRATED_COMPLETION_KINDS | RATING_KINDS
COMPLETION_KINDS = READ_COMPLETION_KINDS | EXPLICIT_REJECTION_KINDS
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
            result = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except (TypeError, ValueError):
            try:
                result = parsedate_to_datetime(raw)
            except (TypeError, ValueError, OverflowError):
                try:
                    result = datetime.strptime(raw, "%Y/%m/%d")
                except (TypeError, ValueError):
                    return None
    if result.tzinfo is None:
        result = result.replace(tzinfo=timezone.utc)
    return result.astimezone(timezone.utc)


def _time_sort_key(value: Any) -> tuple[datetime, str]:
    parsed = _time(value)
    return (
        parsed if parsed is not None else datetime.min.replace(tzinfo=timezone.utc),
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
    if kind in UNRATED_COMPLETION_KINDS:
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
        return kind in READ_COMPLETION_KINDS or _is_explicit_rejection(outcome)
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
    if rating is None or rating <= 0:
        return 0.75, "completed_unrated", 0.4
    if rating >= 4:
        return 1.0, "rating_positive", 1.0
    if 0 < rating <= 2:
        return 0.0, "rating_negative", 1.0
    return 0.5, "rating_neutral", 0.25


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
        return matched.get("id") if matched is not None else None
    ev_time = _time(event.get("occurred_at"))
    eligible: list[Mapping[str, Any]] = []
    for imp in candidate_impressions:
        imp_time = _time(imp.get("exposure_at"))
        if cutoff is not None and imp_time is not None and imp_time >= cutoff:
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


def _reconstruct_impression_outcomes(
    context: Mapping[str, Any],
    cutoff: datetime | None,
) -> list[dict[str, Any]]:
    impression_id = context.get("impression_id")
    outcomes: list[dict[str, Any]] = []

    for item in context.get("inspection_and_import_events", ()):
        ev = item["event"]
        if _is_at_or_after(ev.get("occurred_at"), cutoff):
            continue
        stored = item.get("outcome")
        ev_type = str(ev.get("event_type") or "")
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

    shortlist_events = context.get("candidate_shortlist_events", ())
    if shortlist_events:
        candidate_impressions = context.get("candidate_impressions", ())
        active_explicit: tuple[Any, dict[str, Any]] | None = None
        for item in shortlist_events:
            ev = item["event"]
            if _is_at_or_after(ev.get("occurred_at"), cutoff):
                continue
            ev_type = str(ev.get("event_type") or "")
            if ev_type in {"restore", "maybe_later"}:
                active_explicit = None
                continue
            if ev_type not in {"save", "reject"}:
                continue
            stored = item.get("outcome")
            if stored is not None and stored.get("impression_id") is not None:
                target_imp_id = stored.get("impression_id")
            else:
                target_imp_id = _resolve_candidate_impression_id(
                    candidate_impressions,
                    ev,
                    cutoff=cutoff,
                )
            if target_imp_id is None:
                active_explicit = None
                continue
            label = 1.0 if ev_type == "save" else 0.0
            confidence = (
                stored.get("confidence")
                if stored is not None and stored.get("confidence") is not None
                else (0.8 if ev.get("run_id") is not None else 0.5)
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

    for item in context.get("read_histories", ()):
        ev = item["event"]
        if _is_at_or_after(ev.get("occurred_at"), cutoff):
            continue
        edits = item.get("edits", ())
        stored = item.get("outcome")
        if not edits:
            if stored is not None:
                entry = dict(stored)
                entry["attributed_at"] = ev.get("occurred_at") or stored.get("attributed_at")
                outcomes.append(entry)
            else:
                label, label_kind, confidence = _read_label_from_value(ev.get("value"))
                outcomes.append(
                    {
                        "impression_id": impression_id,
                        "event_id": ev.get("id"),
                        "label": label,
                        "label_kind": label_kind,
                        "confidence": confidence,
                        "attributed_at": ev.get("occurred_at"),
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
                else ev.get("occurred_at")
            )
        else:
            first_meta = _parse_event_metadata(edits[0].get("metadata"))
            effective_value = first_meta.get("previous_value")
            effective_at = ev.get("occurred_at")
        label, label_kind, confidence = _read_label_from_value(effective_value)
        outcomes.append(
            {
                "impression_id": impression_id,
                "event_id": ev.get("id"),
                "read_id": stored.get("read_id") if stored is not None else None,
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
            timestamp if timestamp is not None else datetime.min.replace(tzinfo=timezone.utc),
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

        def fetch(table: str) -> list[dict[str, Any]]:
            return [dict(row) for row in con.execute(f"SELECT * FROM {table}")] if table in tables else []

        result = {
            table: fetch(table)
            for table in (
                "recommendation_runs",
                "recommendation_impressions",
                "recommendation_outcomes",
            )
        }
        if "recommendation_events" in tables:
            result["recommendation_events"] = fetch("recommendation_events")
        return result


def load_rows(source: str | Path | Mapping[str, Any]) -> list[dict[str, Any]]:
    """Load joined recommendation impressions and observed outcomes."""

    data = dict(source) if isinstance(source, Mapping) else _read_json_or_sqlite(Path(source))
    runs = {str(row["id"]): row for row in data.get("recommendation_runs", [])}
    impressions = list(data.get("recommendation_impressions", []))
    outcomes_by_impression: dict[Any, list[Mapping[str, Any]]] = defaultdict(list)
    outcomes_by_imp_event: dict[tuple[Any, Any], Mapping[str, Any]] = {}
    outcomes_by_event_id: dict[Any, list[Mapping[str, Any]]] = defaultdict(list)
    for outcome in data.get("recommendation_outcomes", []):
        imp_id = outcome.get("impression_id")
        outcomes_by_impression[imp_id].append(outcome)
        ev_id = outcome.get("event_id")
        if ev_id is not None:
            outcomes_by_imp_event[(imp_id, ev_id)] = outcome
            outcomes_by_event_id[ev_id].append(outcome)

    raw_events = data.get("recommendation_events")
    if raw_events is None:
        values: list[dict[str, Any]] = []
        for impression in impressions:
            run = runs.get(str(impression.get("run_id")), {})
            candidates = outcomes_by_impression.get(impression.get("id"), [])
            outcome = _select_primary_outcome(candidates)
            raw_confidence = outcome.get("confidence") if outcome is not None else None
            values.append({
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
            })
        return values

    impression_by_run_candidate: dict[tuple[str, Any], Mapping[str, Any]] = {}
    candidate_impressions_map: dict[Any, list[dict[str, Any]]] = defaultdict(list)
    for impression in impressions:
        run = runs.get(str(impression.get("run_id")), {})
        cand_id = impression.get("candidate_id")
        if impression.get("run_id") is not None:
            impression_by_run_candidate[(str(impression.get("run_id")), cand_id)] = impression
        candidate_impressions_map[cand_id].append(
            {
                "id": impression.get("id"),
                "run_id": impression.get("run_id"),
                "exposure_at": (
                    impression.get("visible_at")
                    or impression.get("presented_at")
                    or run.get("created_at")
                ),
            }
        )

    ordered_events = sorted(
        (dict(item) for item in raw_events),
        key=lambda ev: (_time_sort_key(ev.get("occurred_at"))[0], _outcome_seq(ev)),
    )

    inspection_and_import_by_imp: dict[Any, list[dict[str, Any]]] = defaultdict(list)
    shortlist_events_by_cand: dict[Any, list[dict[str, Any]]] = defaultdict(list)
    read_events_by_id: dict[Any, dict[str, Any]] = {}
    read_events_by_read_id: dict[int, list[dict[str, Any]]] = defaultdict(list)
    rating_edits_raw: list[dict[str, Any]] = []
    handled_event_ids: set[Any] = set()

    for ev in ordered_events:
        ev_id = ev.get("id")
        ev_type = str(ev.get("event_type") or "")
        cand_id = ev.get("candidate_id")
        linked_outcomes = outcomes_by_event_id.get(ev_id, []) if ev_id is not None else []

        if ev_type in {"detail_open", "source_open", "librarr_search", "librarr_import"}:
            if ev_id is not None:
                handled_event_ids.add(ev_id)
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
            shortlist_events_by_cand[cand_id].append({"event": ev, "outcome": stored})
        elif ev_type == "read":
            if ev_id is not None:
                handled_event_ids.add(ev_id)
            stored = dict(linked_outcomes[-1]) if linked_outcomes else None
            target_imp_id = None
            if stored is not None and stored.get("impression_id") is not None:
                target_imp_id = stored.get("impression_id")
            elif ev.get("run_id") is not None:
                matched_imp = impression_by_run_candidate.get((str(ev.get("run_id")), cand_id))
                if matched_imp is not None:
                    target_imp_id = matched_imp.get("id")
            record = {
                "event": ev,
                "outcome": stored,
                "impression_id": target_imp_id,
                "edits": [],
            }
            if ev_id is not None:
                read_events_by_id[ev_id] = record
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
            parent_record["edits"].append(edit)

    read_histories_by_imp: dict[Any, list[dict[str, Any]]] = defaultdict(list)
    for record in read_events_by_id.values():
        if record["impression_id"] is not None:
            read_histories_by_imp[record["impression_id"]].append(record)

    values = []
    for impression in impressions:
        imp_id = impression.get("id")
        cand_id = impression.get("candidate_id")
        run = runs.get(str(impression.get("run_id")), {})
        has_shortlist_events = bool(shortlist_events_by_cand.get(cand_id))
        standalone_outcomes = [
            dict(item)
            for item in outcomes_by_impression.get(imp_id, ())
            if (item.get("event_id") is None or item.get("event_id") not in handled_event_ids)
            and not (
                has_shortlist_events
                and str(item.get("label_kind") or "") in {"explicit_feedback", "save", "reject"}
            )
        ]
        event_context = {
            "impression_id": imp_id,
            "candidate_impressions": candidate_impressions_map.get(cand_id, []),
            "inspection_and_import_events": inspection_and_import_by_imp.get(imp_id, []),
            "candidate_shortlist_events": shortlist_events_by_cand.get(cand_id, []),
            "read_histories": [
                {
                    "event": item["event"],
                    "outcome": item["outcome"],
                    "edits": list(item["edits"]),
                }
                for item in read_histories_by_imp.get(imp_id, ())
            ],
            "standalone_outcomes": standalone_outcomes,
        }
        reconstructed = _reconstruct_impression_outcomes(event_context, cutoff=None)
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
