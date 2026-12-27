"""Experimental, local reading-experience cues and bounded reader affinity.

This module does not read storage, call providers, or change ranking by itself.
See docs/reading-experience.md before using these deliberately sparse signals.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
import json
import math
import re
from typing import Any

from .dnf_reasons import normalize_dnf_reason, normalize_stored_affects_taste, resolve_dnf_affects_taste
from .mood_pace import normalize_pace, parse_stored_moods
from .review_dimensions import parse_stored_review_dimensions

# Literal descriptors only; genre labels, plot events, generic praise and
# private review/notes fields are deliberately not signals.
_PHRASES: dict[str, tuple[str, ...]] = {
    "pace_fast": ("fast-paced", "fast paced", "briskly paced"),
    "pace_slow": ("slow-paced", "slow paced", "deliberate pace", "unhurried pace"),
    "prose_lyrical": ("lyrical prose", "lyrically written"),
    "prose_spare": ("spare prose", "minimalist prose"),
    "complexity_dense": ("dense prose", "complex prose", "highly technical"),
    "complexity_accessible": ("accessible prose", "straightforward prose"),
    "focus_character": ("character-driven", "character driven"),
    "focus_plot": ("plot-driven", "plot driven"),
    "depth_detailed": ("detailed analysis",),
    "depth_researched": ("deeply researched",),
    "structure_nonlinear": ("nonlinear narrative", "non-linear narrative", "nonlinear structure"),
    "structure_multiple": ("told from multiple perspectives", "alternating perspectives"),
    "mood_dark": ("dark in tone", "dark tone"),
    "mood_funny": ("humorous tone", "comic tone"),
    "mood_hopeful": ("hopeful tone",),
    "mood_tense": ("tense atmosphere",),
    "mood_reflective": ("reflective tone",),
}
_LABELS = {
    "pace_fast": "fast pacing", "pace_slow": "slow pacing", "pace_medium": "medium pacing",
    "prose_lyrical": "lyrical prose", "prose_spare": "spare prose",
    "complexity_dense": "dense writing", "complexity_accessible": "accessible writing",
    "focus_character": "character focus", "focus_plot": "plot focus",
    "depth_detailed": "detailed analysis", "depth_researched": "detailed research",
    "structure_nonlinear": "a nonlinear narrative",
    "structure_multiple": "multiple perspectives",
}
_LABELS.update({f"mood_{mood}": f"{'an' if mood[0] in 'aeiou' else 'a'} {mood} mood" for mood in (
    "adventurous", "challenging", "dark", "emotional", "funny", "hopeful", "informative",
    "inspiring", "lighthearted", "mysterious", "reflective", "relaxing", "sad", "tense",
)})
_SOURCES = {"recorded": 1.0, "subject": 0.65, "description": 0.4}
_CONFLICTS = (
    frozenset({"pace_fast", "pace_medium", "pace_slow"}),
    frozenset({"prose_lyrical", "prose_spare"}),
    frozenset({"complexity_dense", "complexity_accessible"}),
    frozenset({"focus_character", "focus_plot"}),
)
_UNCERTAIN = re.compile(
    r"\b(?:no|not|never|without|neither|nor|lacks?|avoid(?:s|ed)?|rather than|"
    r"maybe|perhaps|possibly|might|may|could|seems?|allegedly|reportedly|"
    r"claims?|supposedly|isn.t|wasn.t|doesn.t|don.t|is not|is it)\b", re.I,
)
# Reject entire clauses that quote or question a descriptor: source copy can
# quote a reviewer or compare a different book, rather than describe this one.
_UNRELIABLE = re.compile(r"[?\"“”‘’]|\b(?:unlike|compared (?:to|with)|rather than)\b", re.I)
_BOOK_CONTEXT = re.compile(r"\b(?:book|novel|novella|story|narrative|memoir|fiction|nonfiction|thriller|prose|writing)\b", re.I)
_PACE_SUBJECT = re.compile(r"^\s*(?:novel|novella|book|story|narrative|thriller)\b", re.I)
_PACE_PREDICATE = re.compile(r"\b(?:novel|novella|book|story|narrative|thriller)\s+(?:is|feels|remains)\s+(?:a\s+)?$", re.I)
_PATTERNS = {
    cue: tuple(re.compile(r"(?<!\w)" + re.escape(p) + r"(?!\w)", re.I) for p in phrases)
    for cue, phrases in _PHRASES.items()
}
_MAX_POINTS = 4.0
_PRIOR = 6.0


def _subject_values(raw: Any) -> list[str]:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (ValueError, TypeError):
            raw = [raw]
    if not isinstance(raw, (list, tuple, set, frozenset)):
        return []
    return [value for value in raw if isinstance(value, str)]


def extract_experience(book: Mapping[str, Any]) -> dict[str, str]:
    """Return canonical cue -> provenance without exposing source text.

    Structured moods and pace take precedence over catalog labels and copy.
    Explicit contradictory values in a family are all treated as unknown.
    """
    if not isinstance(book, Mapping):
        return {}
    found: dict[str, set[str]] = {}

    def add(key: str, source: str) -> None:
        found.setdefault(key, set()).add(source)

    pace_raw = book.get("pace")
    if isinstance(pace_raw, str) and not re.search(r"[,;|/]", pace_raw):
        pace = normalize_pace(pace_raw)
        if pace:
            add(f"pace_{pace}", "recorded")
    for mood in parse_stored_moods(book.get("moods")):
        add(f"mood_{mood}", "recorded")

    for field in ("catalog_subjects", "genres", "rm_genres"):
        for subject in _subject_values(book.get(field)):
            text = " ".join(subject.strip().casefold().split())
            for cue, phrases in _PHRASES.items():
                if text in phrases:
                    add(cue, "subject")

    description = book.get("description")
    if isinstance(description, str) and len(description) <= 50000:
        for clause in re.split(r"[.;!\n]+", description):
            if _UNCERTAIN.search(clause) or _UNRELIABLE.search(clause) or not _BOOK_CONTEXT.search(clause):
                continue
            for cue, patterns in _PATTERNS.items():
                for pattern in patterns:
                    match = pattern.search(clause)
                    if not match or (match.start() and clause[match.start() - 1] == "'") or (
                        match.end() < len(clause) and clause[match.end()] == "'"
                    ):
                        continue
                    if cue.startswith("pace_") and not (
                        _PACE_SUBJECT.search(clause[match.end():])
                        or _PACE_PREDICATE.search(clause[:match.start()])
                    ):
                        continue
                    add(cue, "description")
                    break

    # Contradictory recorded labels are unknown. A recorded pace takes
    # precedence over less reliable copy, which may use 'slow burn' loosely.
    recorded_paces = {key for key in found if key.startswith("pace_") and "recorded" in found[key]}
    if recorded_paces:
        for key in list(found):
            if key.startswith("pace_") and key not in recorded_paces:
                del found[key]
    for family in _CONFLICTS:
        present = family & found.keys()
        if len(present) > 1:
            for key in present:
                del found[key]
    return {
        cue: min(sources, key=lambda source: -_SOURCES[source])
        for cue, sources in sorted(found.items())
    }


def _dimension(cue: str) -> str | None:
    if cue == "focus_character":
        return "characters"
    if cue == "focus_plot":
        return "plot"
    if cue.startswith(("prose_", "complexity_")):
        return "writing"
    if cue.startswith("mood_"):
        return "atmosphere"
    return None


def _rating_sign(value: Any) -> int:
    if (isinstance(value, bool) or not isinstance(value, (float, int))
            or not 0 < value <= 5 or not math.isfinite(value)):
        return 0
    return 1 if 4 <= value <= 5 else -1 if 0 < value <= 2.5 else 0


def _row_id(row: Mapping[str, Any]) -> int | str | None:
    value = row.get("id")
    if isinstance(value, bool):
        return None
    if isinstance(value, int) and value > 0:
        return value
    if isinstance(value, str) and value and len(value) <= 128:
        return value
    return None


@dataclass(frozen=True, slots=True)
class ExperienceAdjustment:
    points: float
    explanation: str | None


@dataclass(frozen=True, slots=True)
class ExperienceProfile:
    """Private normalized observations, keyed by caller-supplied stable read ID."""

    observations: tuple[tuple[int | str, tuple[tuple[str, str, int], ...]], ...]

    @classmethod
    def from_history(cls, rows: Iterable[Mapping[str, Any]]) -> ExperienceProfile:
        records = list(rows)
        counts = Counter(_row_id(row) for row in records if isinstance(row, Mapping))
        observations = []
        for row in records:
            if not isinstance(row, Mapping):
                continue
            row_id = _row_id(row)
            if row_id is None or counts[row_id] != 1 or row.get("exclude_from_recommendations") not in (None, False, 0):
                continue
            cues = extract_experience(row)
            dimensions = parse_stored_review_dimensions(row.get("review_dimensions"))
            is_dnf = row.get("status") == "dnf" or row.get("event_type") == "dnf"
            reason = normalize_dnf_reason(row.get("dnf_reason"))
            affects_raw = row.get("affects_taste")
            affects = normalize_stored_affects_taste(affects_raw)
            if is_dnf and (affects_raw is not None and affects is None):
                continue
            evidence = []
            for cue, source in cues.items():
                if is_dnf:
                    if not resolve_dnf_affects_taste(reason, affects):
                        continue
                    # A DNF does not say whether the book was too fast or too
                    # slow. It is evidence only for the explicitly known cue.
                    applies = (reason == "pacing" and cue.startswith("pace_")) or (
                        reason == "writing_style" and cue.startswith(("prose_", "complexity_")))
                    sign = -1 if applies else 0
                else:
                    dimension = _dimension(cue)
                    sign = _rating_sign(dimensions[dimension]) if dimension in dimensions else _rating_sign(row.get("rating"))
                if sign:
                    evidence.append((cue, source, sign))
            if evidence:
                observations.append((row_id, tuple(evidence)))
        return cls(tuple(sorted(observations, key=lambda entry: (type(entry[0]).__name__, str(entry[0])))))

    def adjustment(self, candidate: Mapping[str, Any], *, excluded_ids: Iterable[int | str] = ()) -> ExperienceAdjustment:
        return self.adjustment_from_cues(extract_experience(candidate), excluded_ids=excluded_ids)

    def adjustment_from_cues(self, cues: Mapping[str, str], *, excluded_ids: Iterable[int | str] = ()) -> ExperienceAdjustment:
        """Score serialized candidate cues without re-reading catalog text."""
        if not isinstance(cues, Mapping) or any(
            not isinstance(key, str) or key not in _LABELS or not isinstance(source, str) or source not in _SOURCES
            for key, source in cues.items()
        ) or any(len(family & cues.keys()) > 1 for family in _CONFLICTS):
            raise ValueError("Invalid candidate experience cues")
        excluded = set(excluded_ids)
        contributions: list[tuple[float, str, bool]] = []
        for cue, candidate_source in cues.items():
            matches = [(source, sign) for row_id, entries in self.observations if row_id not in excluded
                       for key, source, sign in entries if key == cue]
            if len(matches) < 2:
                continue
            total = sum(_SOURCES[source] for source, _ in matches)
            signed = sum(_SOURCES[source] * sign for source, sign in matches)
            contribution = _MAX_POINTS * signed / (_PRIOR + total) * _SOURCES[candidate_source]
            if contribution:
                marketing = candidate_source == "description" or any(source == "description" for source, _ in matches)
                contributions.append((contribution, cue, marketing))
        if not contributions:
            return ExperienceAdjustment(0.0, None)
        points = round(sum(value for value, _, _ in contributions) / len(contributions), 4)
        if abs(points) < 0.01:
            return ExperienceAdjustment(0.0, None)
        eligible = [entry for entry in contributions if entry[0] * points > 0]
        _, cue, marketing = max(eligible, key=lambda entry: (abs(entry[0]), entry[1]))
        direction = "favors" if points > 0 else "has been less positive about"
        source = "Catalog descriptions suggest" if marketing else "Recorded details indicate"
        explanation = f"{source} {_LABELS[cue]}; your past feedback {direction} this cue"
        if points < 0:
            explanation = "Reduced: " + explanation
        return ExperienceAdjustment(points, explanation)

    def to_dict(self) -> dict[str, Any]:
        """Return versioned private replay data, without source text or book names."""
        return {"version": 1, "observations": [
            {"id": row_id, "cues": [[cue, source, sign] for cue, source, sign in cues]}
            for row_id, cues in self.observations
        ]}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ExperienceProfile:
        """Validate replay data rather than trusting caller-supplied weights."""
        if not isinstance(data, Mapping) or type(data.get("version")) is not int or data.get("version") != 1 or not isinstance(data.get("observations"), list):
            raise ValueError("Invalid experience profile")
        observations = []
        seen = set()
        for row in data["observations"]:
            if not isinstance(row, Mapping) or (row_id := _row_id(row)) is None or row_id in seen:
                raise ValueError("Invalid experience observation")
            seen.add(row_id)
            raw = row.get("cues")
            if not isinstance(raw, list) or not raw:
                raise ValueError("Invalid experience cues")
            cues = []
            seen_cues = set()
            for item in raw:
                if not isinstance(item, list) or len(item) != 3:
                    raise ValueError("Invalid experience cue")
                cue, source, sign = item
                if not isinstance(cue, str) or cue not in _LABELS or cue in seen_cues or not isinstance(source, str) or source not in _SOURCES or type(sign) is not int or sign not in (-1, 1):
                    raise ValueError("Invalid experience cue")
                seen_cues.add(cue)
                cues.append((cue, source, sign))
            if any(len(family & seen_cues) > 1 for family in _CONFLICTS):
                raise ValueError("Conflicting experience cues")
            observations.append((row_id, tuple(sorted(cues))))
        return cls(tuple(sorted(observations, key=lambda entry: (type(entry[0]).__name__, str(entry[0])))))
