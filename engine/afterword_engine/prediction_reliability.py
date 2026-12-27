"""Experimental, forward-only reliability gate for archived prediction scores.

This module performs no I/O. Callers must supply verified, as-of-reconstructed
observations and exact replayed arm scores; see docs/prediction-reliability.md.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
import math
import random
from statistics import pstdev
from typing import Any

import numpy as np

from .evaluation import _time, ips_auc
from .scoring_evidence import (
    SCORING_POLICY_VERSION,
    V6_SCORING_POLICY_VERSION, V7_SCORING_POLICY_VERSION,
    V8_SCORING_POLICY_VERSION, V9_SCORING_POLICY_VERSION, V10_SCORING_POLICY_VERSION,
)

SIGNALS = ("save", "rating")
SCORING_POLICY_NAMES = {
    "v6": V6_SCORING_POLICY_VERSION,
    "v7": V7_SCORING_POLICY_VERSION,
    "v8": V8_SCORING_POLICY_VERSION,
    "v9": V9_SCORING_POLICY_VERSION,
    "v10": V10_SCORING_POLICY_VERSION,
}
SCORING_POLICIES = frozenset(SCORING_POLICY_NAMES.values())
_BOOTSTRAP = 1000
_MIN_ROWS = 200
_MIN_RUNS = 20
_MIN_CLASS = 20
_MIN_EFFECTIVE = 100.0
_MIN_CHANGED = 30
_MIN_CHANGED_RUNS = 10
_MIN_DELTA_SD = 0.1
_MIN_GAIN = 0.005
_MIN_VALID_FRACTION = 0.99
_PROPENSITY_FLOOR = 0.2


@dataclass(frozen=True, slots=True)
class ObservationSnapshot:
    """Identity-verified replay observations reconstructed strictly as of a cutoff.

    The caller is responsible for identity, model-policy and replay validation,
    and for reconstructing reversals *at this cutoff*, not from current state.
    """
    as_of: datetime
    observations: tuple[Mapping[str, Any], ...]
    known_exposure_identities: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class ReliabilityPolicy:
    prediction_policy: str
    as_of: datetime
    save_factor: float = 1.0
    rating_factor: float = 1.0
    scoring_policy_version: str = SCORING_POLICY_VERSION

    def factor(self, signal: str) -> float:
        if signal == "save":
            return self.save_factor
        if signal == "rating":
            return self.rating_factor
        raise ValueError("Unknown prediction signal")


def _timestamp(value: Any) -> datetime | None:
    # Day-only dates do not establish event ordering within the day.
    if isinstance(value, str) and len(value.strip()) <= 10:
        return None
    return _time(value)


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except (ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _cohort(snapshot: ObservationSnapshot, signal: str, policy_id: str, *,
            scoring_policy_version: str = SCORING_POLICY_VERSION,
            exclude_identity: str | None = None, after: datetime | None = None,
            exclude_identities: frozenset[str] = frozenset()) -> tuple[list[dict[str, Any]], dict[str, int]]:
    cutoff = _timestamp(snapshot.as_of)
    if cutoff is None:
        raise ValueError("A precise snapshot cutoff is required")
    if signal not in SIGNALS or not isinstance(policy_id, str) or not policy_id.strip():
        raise ValueError("Signal and exact prediction policy are required")
    if scoring_policy_version not in SCORING_POLICIES:
        raise ValueError("A supported scoring policy version is required")
    rejected: Counter[str] = Counter()
    eligible = []
    for item in snapshot.observations:
        if not isinstance(item, Mapping):
            rejected["invalid"] += 1
            continue
        if item.get("signal") != signal:
            continue
        if item.get("scoring_policy_version") != scoring_policy_version:
            rejected["other_or_missing_scoring_policy"] += 1
            continue
        identity, run = item.get("identity"), item.get("run_id")
        if not isinstance(identity, str) or not identity or not isinstance(run, str) or not run:
            rejected["missing_identity_or_run"] += 1
            continue
        if identity == exclude_identity or identity in exclude_identities:
            rejected["excluded_identity"] += 1
            continue
        if item.get("prediction_policy") != policy_id:
            rejected["other_or_missing_policy"] += 1
            continue
        shown, observed, scored = (_timestamp(item.get(k)) for k in ("presented_at", "attributed_at", "scored_at"))
        if shown is None or observed is None or scored is None or not scored <= shown < observed < cutoff:
            rejected["unverified_timing"] += 1
            continue
        if after is not None and (shown <= after or scored <= after):
            rejected["before_holdout"] += 1
            continue
        kind = item.get("label_kind")
        allowed = {"save", "reject", "explicit_feedback"} if signal == "save" else {
            "rating_positive", "rating_neutral", "rating_negative"}
        label = _number(item.get("label"))
        if kind not in allowed or label not in (0.0, 1.0):
            rejected["invalid_outcome"] += 1
            continue
        if signal == "save" and ((kind == "save" and label != 1) or (kind == "reject" and label != 0)):
            rejected["invalid_outcome"] += 1
            continue
        scores = [_number(item.get(k)) for k in ("full", "half", "zero")]
        propensity, confidence = _number(item.get("propensity")), _number(item.get("confidence"))
        prediction = _number(item.get("prediction"))
        if (any(v is None or not 0 <= v <= 100 for v in scores) or propensity is None
                or not 0 < propensity <= 1 or confidence is None or not 0 < confidence <= 1
                or prediction is None or (signal == "save" and not 0 <= prediction <= 100)
                or (signal == "rating" and not 0 < prediction <= 5)):
            rejected["invalid_scores_or_weights"] += 1
            continue
        eligible.append({**item, "label": int(label), "presented_at": shown,
                         "attributed_at": observed, "scored_at": scored})

    # One work per channel: select the earliest qualifying exposure, regardless
    # of outcome or score. Ties are ambiguous, so exclude that work entirely.
    by_identity: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in eligible:
        by_identity[row["identity"]].append(row)
    unique = []
    for rows in by_identity.values():
        rows.sort(key=lambda row: row["presented_at"])
        if len(rows) > 1 and rows[0]["presented_at"] == rows[1]["presented_at"]:
            rejected["ambiguous_first_exposure"] += len(rows)
            continue
        unique.append(rows[0])
        rejected["repeated_work"] += len(rows) - 1
    return unique, dict(rejected)


def _paired_runs(rows: Iterable[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        groups[row["run_id"]].append(row)
    return [groups[key] for key in sorted(groups) if {row["label"] for row in groups[key]} == {0, 1}]


def _macro(groups: list[list[dict[str, Any]]], key: str) -> float | None:
    values = [ips_auc(group, score_key=key) for group in groups]
    if not values or any(value is None for value in values):
        return None
    return sum(value for value in values if value is not None) / len(values)


def _diagnostics(rows: list[dict[str, Any]], groups: list[list[dict[str, Any]]]) -> dict[str, Any]:
    paired = [row for group in groups for row in group]
    weights = [row["confidence"] / max(_PROPENSITY_FLOOR, row["propensity"]) for row in paired]
    ess = sum(weights) ** 2 / sum(w * w for w in weights) if weights else 0.0
    return {
        "eligible_works": len(rows), "paired_works": len(paired), "paired_runs": len(groups),
        "positive": sum(row["label"] == 1 for row in paired),
        "negative": sum(row["label"] == 0 for row in paired), "effective_works": ess,
        "propensity_floored": sum(row["propensity"] < _PROPENSITY_FLOOR for row in paired),
    }


def _gate(diagnostics: Mapping[str, Any]) -> list[str]:
    return [name for name, minimum in (
        ("paired_works", _MIN_ROWS), ("paired_runs", _MIN_RUNS),
        ("positive", _MIN_CLASS), ("negative", _MIN_CLASS), ("effective_works", _MIN_EFFECTIVE),
    ) if diagnostics[name] < minimum]


def _compare(groups: list[list[dict[str, Any]]], arm: str) -> dict[str, Any]:
    rows = [row for group in groups for row in group]
    changed = [row for row in rows if abs(row[arm] - row["full"]) >= 0.05]
    sd = pstdev([row[arm] - row["full"] for row in rows]) if len(rows) > 1 else 0.0
    result: dict[str, Any] = {"changed_works": len(changed), "changed_runs": len({r["run_id"] for r in changed}),
                              "delta_standard_deviation": sd}
    if len(changed) < _MIN_CHANGED or result["changed_runs"] < _MIN_CHANGED_RUNS or sd < _MIN_DELTA_SD:
        result["insufficient_variation"] = True
        return result
    full, alternative = _macro(groups, "full"), _macro(groups, arm)
    if full is None or alternative is None:
        return result
    rng = random.Random(6142)
    deltas = []
    for _ in range(_BOOTSTRAP):
        sample = rng.choices(groups, k=len(groups))
        old, new = _macro(sample, "full"), _macro(sample, arm)
        if old is not None and new is not None:
            deltas.append(new - old)
    lower = float(np.quantile(deltas, 0.01)) if len(deltas) >= _MIN_VALID_FRACTION * _BOOTSTRAP else None
    interval = np.quantile(deltas, [0.025, 0.975]).tolist() if lower is not None else None
    result.update({"full_auc": full, "arm_auc": alternative, "delta": alternative - full,
                   "bootstrap_draws": _BOOTSTRAP, "bootstrap_valid": len(deltas), "lower_99": lower,
                   "delta_ci95": interval})
    return result


def fit_policy(snapshot: ObservationSnapshot, prediction_policy: str, *,
               scoring_policy_version: str = SCORING_POLICY_VERSION,
               exclude_identity: str | None = None) -> tuple[ReliabilityPolicy, dict[str, Any]]:
    """Fit two independent discount gates using strictly prior paired run data.

    This is observational, exploratory evidence; factors are 1 unless an arm
    clears all fixed gates. No outcome labels are inferred from missing data.
    """
    as_of = _timestamp(snapshot.as_of)
    if as_of is None:
        raise ValueError("A precise cutoff is required")
    factors = {}
    diagnostics: dict[str, Any] = {}
    for signal in SIGNALS:
        rows, rejected = _cohort(snapshot, signal, prediction_policy, scoring_policy_version=scoring_policy_version,
                                 exclude_identity=exclude_identity)
        groups = _paired_runs(rows)
        stats = _diagnostics(rows, groups)
        below = _gate(stats)
        report: dict[str, Any] = {**stats, "excluded": rejected, "below_minimum": below}
        factor = 1.0
        if not below:
            report["half"] = _compare(groups, "half")
            report["zero"] = _compare(groups, "zero")
            # Prefer the smaller change when both arms meet the same fixed test.
            for arm, value in (("half", 0.5), ("zero", 0.0)):
                lower = report[arm].get("lower_99")
                if lower is not None and lower > _MIN_GAIN:
                    factor = value
                    break
        report["selected_factor"] = factor
        factors[signal] = factor
        diagnostics[signal] = report
    # Each arm holds the other component fixed. Two simultaneous discounts
    # have not been evaluated together and must not be composed implicitly.
    if factors["save"] < 1 and factors["rating"] < 1:
        for signal in SIGNALS:
            factors[signal] = 1.0
            diagnostics[signal]["selected_factor"] = 1.0
            diagnostics[signal]["simultaneous_discount_withheld"] = True
    return ReliabilityPolicy(prediction_policy, as_of, factors["save"], factors["rating"],
                             scoring_policy_version), diagnostics


def evaluate_forward(train: ObservationSnapshot, holdout: ObservationSnapshot,
                     prediction_policy: str, *,
                     scoring_policy_version: str = SCORING_POLICY_VERSION) -> dict[str, Any]:
    """Fit at train cutoff, then evaluate frozen arms on later, distinct works.

    Both snapshots must be reconstructed as of their respective cutoffs. A
    single profile's repeated recommendation runs are not independent people.
    """
    policy, training = fit_policy(train, prediction_policy, scoring_policy_version=scoring_policy_version)
    holdout_cutoff = _timestamp(holdout.as_of)
    if holdout_cutoff is None or holdout_cutoff <= policy.as_of:
        raise ValueError("Holdout must end after the training cutoff")
    # Exclude any training work from either facet, not only labeled works in the
    # corresponding holdout facet. Callers should additionally purge all prior
    # exposures, including unlabeled ones, before constructing the holdout.
    prior_identities = train.known_exposure_identities | frozenset(
        row["identity"] for signal in SIGNALS
        for row in _cohort(train, signal, prediction_policy, scoring_policy_version=scoring_policy_version)[0]
    )
    tests: dict[str, Any] = {}
    for signal in SIGNALS:
        rows, rejected = _cohort(holdout, signal, prediction_policy, scoring_policy_version=scoring_policy_version,
                                 after=policy.as_of,
                                 exclude_identities=prior_identities)
        groups = _paired_runs(rows)
        stats = _diagnostics(rows, groups)
        below = _gate(stats)
        report: dict[str, Any] = {**stats, "excluded": rejected, "below_minimum": below,
                                  "selected_factor": policy.factor(signal)}
        if not below:
            report["half"] = _compare(groups, "half")
            report["zero"] = _compare(groups, "zero")
            paired = [row for group in groups for row in group]
            weights = [row["confidence"] / max(_PROPENSITY_FLOOR, row["propensity"]) for row in paired]
            total = sum(weights)
            report["mean_prediction"] = sum(w * r["prediction"] for w, r in zip(weights, paired, strict=True)) / total
            report["observed_positive_rate"] = sum(w * r["label"] for w, r in zip(weights, paired, strict=True)) / total
            if signal == "save":
                report["brier"] = sum(w * (r["prediction"] / 100 - r["label"]) ** 2 for w, r in zip(weights, paired, strict=True)) / total
        tests[signal] = report
    return {"scope": "One profile; observed, paired runs only; not a causal or population estimate.",
            "scoring_policy_version": scoring_policy_version,
            "training": training, "holdout": tests}
