"""Small, locally derived taste context for optional LLM scoring.

This module deliberately has no persistence of its own. Its stable inputs are a
profile's eligible ratings, verified catalog subjects attached in memory, and
the active save/reject decisions. Keeping the derivation local avoids creating
a second cache that could outlive a corrected rating, reversed decision, or
profile restore.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import json
import re
from typing import Any, Mapping, Sequence


MAX_INTERESTS = 8
MAX_CONTRASTS = 4
MAX_COUNTEREXAMPLES = 4
MAX_EVIDENCE_PER_BOOK = 3
MAX_CONTEXT_CHARS = 12_000
MAX_EVIDENCE_LABEL_CHARS = 54
MAX_EVIDENCE_TITLE_CHARS = 72
MIN_INTEREST_RATINGS = 2
RATING_PRIOR_STRENGTH = 4.0
CHOICE_PRIOR_STRENGTH = 4.0

_WORD_RE = re.compile(r"[a-z0-9][a-z0-9'-]{1,}")
_TOPIC_TOKEN_RE = re.compile(r"[a-z0-9]+")
_STOP_WORDS = frozenset(
    "a an and as at by for from in into of on or the to with book books novel "
    "story stories volume part edition complete collected illustrated revised "
    "life lives memoir autobiography guide introduction handbook companion read "
    "reader writer".split()
)
_GENERIC_TOPICS = frozenset({"fiction", "general fiction", "books", "literature"})


@dataclass(frozen=True)
class Evidence:
    kind: str
    title: str
    author: str
    topics: tuple[str, ...]
    rating: float | None = None
    saved: bool | None = None
    order: int = 0


@dataclass(frozen=True)
class Interest:
    label: str
    rating_count: int
    rating_mean: float | None
    rating_calibrated: float | None
    rating_confidence: float
    save_count: int
    save_calibrated: float | None
    save_confidence: float
    score: float


@dataclass(frozen=True)
class RatingContrast:
    topic: str
    liked: Evidence
    disliked: Evidence


@dataclass(frozen=True)
class Counterexample:
    topic: str
    evidence: Evidence


@dataclass(frozen=True)
class ReaderTasteProfile:
    baseline_rating: float
    rated_count: int
    decision_count: int
    interests: tuple[Interest, ...]
    rating_contrasts: tuple[RatingContrast, ...]
    counterexamples: tuple[Counterexample, ...]
    rated_evidence: tuple[Evidence, ...]
    decision_evidence: tuple[Evidence, ...]


@dataclass(frozen=True)
class CandidateEvidence:
    lines: tuple[str, ...]
    uncertainty: float
    matched_topics: tuple[str, ...]
    evidence: tuple[Evidence, ...] = ()


def _clean(value: Any, limit: int) -> str:
    return " ".join(str(value or "").replace("|", "/").split())[:limit]


def _float(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if 0.0 < parsed <= 5.0 else None


def _json_list(value: Any) -> list[Any]:
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value or "[]")
        except (TypeError, ValueError):
            return []
        return parsed if isinstance(parsed, list) else []
    return []


def _topic(value: Any) -> str:
    topic = _clean(value, MAX_EVIDENCE_LABEL_CHARS).strip(" -,:;/.")
    if not topic or topic.casefold() in _GENERIC_TOPICS or not _normalized_tokens(topic):
        return ""
    return topic


def _normalized_tokens(value: Any) -> tuple[str, ...]:
    """Normalize lexical cues, dropping words that add little topic meaning."""
    return tuple(
        word
        for word in _TOPIC_TOKEN_RE.findall(str(value or "").casefold())
        if word not in _STOP_WORDS and word not in {"fiction", "literature", "general"}
    )


def _title_cues(value: Any) -> tuple[str, ...]:
    """Extract title cues without treating them as catalog subjects."""
    return tuple(dict.fromkeys(_normalized_tokens(value)[:5]))


def _topics(item: Mapping[str, Any]) -> tuple[str, ...]:
    raw = item.get("catalog_subjects")
    if not raw:
        raw = item.get("genres")
    topics = tuple(dict.fromkeys(filter(None, (_topic(value) for value in _json_list(raw)))))
    return topics[:5]


def _evidence(item: Mapping[str, Any], kind: str, order: int) -> Evidence | None:
    title = _clean(item.get("title"), MAX_EVIDENCE_TITLE_CHARS)
    author = _clean(item.get("author"), 54)
    topics = _topics(item)
    rating = _float(item.get("rating")) if kind == "rating" else None
    saved_value = item.get("saved")
    if kind == "decision":
        saved = saved_value is True or saved_value == 1
    else:
        saved = None
    if not title and not topics:
        return None
    if kind == "rating" and rating is None:
        return None
    return Evidence(kind, title, author, topics, rating, saved, order)


def build_taste_profile(
    history: Sequence[Mapping[str, Any]], decisions: Sequence[Mapping[str, Any]]
) -> ReaderTasteProfile:
    """Build a calibrated, multi-interest profile from local rating evidence."""
    rated = tuple(
        evidence
        for index, item in enumerate(history)
        if (evidence := _evidence(item, "rating", index)) is not None
    )
    chosen = tuple(
        evidence
        for index, item in enumerate(decisions)
        if (evidence := _evidence(item, "decision", index)) is not None
    )
    ratings = [entry.rating for entry in rated if entry.rating is not None]
    baseline = sum(ratings) / len(ratings) if ratings else 3.5

    rating_by_topic: dict[str, list[Evidence]] = defaultdict(list)
    choices_by_topic: dict[str, list[Evidence]] = defaultdict(list)
    for entry in rated:
        for topic in entry.topics:
            rating_by_topic[topic.casefold()].append(entry)
    for entry in chosen:
        for topic in entry.topics:
            choices_by_topic[topic.casefold()].append(entry)

    labels = {
        topic.casefold(): topic
        for entry in (*rated, *chosen)
        for topic in entry.topics
    }
    save_baseline = (
        sum(entry.saved is True for entry in chosen) / len(chosen) if chosen else 0.5
    )
    interests: list[Interest] = []
    for key, label in labels.items():
        topic_ratings = rating_by_topic.get(key, [])
        topic_choices = choices_by_topic.get(key, [])
        topic_values = [entry.rating for entry in topic_ratings if entry.rating is not None]
        rating_count = len(topic_values)
        rating_mean = sum(topic_values) / rating_count if rating_count else None
        rating_confidence = rating_count / (rating_count + RATING_PRIOR_STRENGTH)
        rating_calibrated = (
            (sum(topic_values) + baseline * RATING_PRIOR_STRENGTH)
            / (rating_count + RATING_PRIOR_STRENGTH)
            if rating_count
            else None
        )
        save_count = len(topic_choices)
        save_confidence = save_count / (save_count + CHOICE_PRIOR_STRENGTH)
        save_calibrated = (
            (
                sum(entry.saved is True for entry in topic_choices)
                + save_baseline * CHOICE_PRIOR_STRENGTH
            )
            / (save_count + CHOICE_PRIOR_STRENGTH)
            if save_count
            else None
        )
        rating_signal = (
            abs(rating_calibrated - baseline) * rating_confidence / 4.0
            if rating_calibrated is not None
            else 0.0
        )
        choice_signal = (
            abs(save_calibrated - save_baseline) * save_confidence
            if save_calibrated is not None
            else 0.0
        )
        if rating_count < MIN_INTEREST_RATINGS and save_count < 4:
            continue
        interests.append(
            Interest(
                label=label,
                rating_count=rating_count,
                rating_mean=rating_mean,
                rating_calibrated=rating_calibrated,
                rating_confidence=rating_confidence,
                save_count=save_count,
                save_calibrated=save_calibrated,
                save_confidence=save_confidence,
                score=max(rating_signal, choice_signal),
            )
        )
    interests.sort(
        key=lambda interest: (
            -interest.score,
            -(interest.rating_count + interest.save_count),
            interest.label.casefold(),
        )
    )
    selected = tuple(interests[:MAX_INTERESTS])

    contrasts: list[RatingContrast] = []
    counterexamples: list[Counterexample] = []
    for interest in selected:
        same_topic = rating_by_topic.get(interest.label.casefold(), [])
        liked = [entry for entry in same_topic if entry.rating is not None and entry.rating >= 4.0]
        disliked = [entry for entry in same_topic if entry.rating is not None and entry.rating <= 2.5]
        if liked and disliked:
            pair = max(
                ((good, poor) for good in liked for poor in disliked),
                key=lambda pair: (pair[0].rating or 0) - (pair[1].rating or 0),
            )
            contrasts.append(RatingContrast(interest.label, *pair))
            counterexamples.append(Counterexample(interest.label, pair[1]))
        elif disliked and interest.rating_calibrated is not None and interest.rating_calibrated >= baseline:
            counterexamples.append(Counterexample(interest.label, disliked[0]))

    return ReaderTasteProfile(
        baseline_rating=baseline,
        rated_count=len(rated),
        decision_count=len(chosen),
        interests=selected,
        rating_contrasts=tuple(contrasts[:MAX_CONTRASTS]),
        counterexamples=tuple(counterexamples[:MAX_COUNTEREXAMPLES]),
        rated_evidence=rated,
        decision_evidence=chosen,
    )


def attach_verified_history_topics(history: list[dict[str, Any]], *, connection=None) -> None:
    """Attach only the existing verified subject feature, for local fitting."""
    from .database import connect
    from .ingestion import attach_verified_read_subjects

    if connection is not None:
        attach_verified_read_subjects(connection, history)
    else:
        with connect() as con:
            attach_verified_read_subjects(con, history)


def render_profile(profile: ReaderTasteProfile) -> str:
    """Render a compact, evidence-calibrated profile for a cached prompt prefix."""
    lines = [
        "LOCAL READER TASTE PROFILE (derived from ratings and current save/reject decisions)",
        f"Rating baseline: {profile.baseline_rating:.2f}/5 from {profile.rated_count} eligible ratings.",
        "Topic rating averages are shrunk toward that baseline; sparse or missing evidence is uncertain.",
    ]
    if profile.interests:
        lines.append("Observed interests and counter-signals:")
        for interest in profile.interests:
            bits = []
            if interest.rating_calibrated is not None:
                delta = interest.rating_calibrated - profile.baseline_rating
                direction = "above" if delta > 0.15 else "below" if delta < -0.15 else "near"
                bits.append(
                    f"rated {interest.rating_calibrated:.2f}/5 {direction} baseline "
                    f"({interest.rating_count} works; confidence {interest.rating_confidence:.0%})"
                )
            if interest.save_calibrated is not None:
                bits.append(
                    f"save rate {interest.save_calibrated:.0%} after shrinkage "
                    f"({interest.save_count} decisions; confidence {interest.save_confidence:.0%})"
                )
            lines.append(f"- {_clean(interest.label, MAX_EVIDENCE_LABEL_CHARS)}: " + "; ".join(bits))
    else:
        lines.append("No topic has enough verified evidence for a stable preference; treat fit as uncertain.")
    if profile.rating_contrasts:
        lines.append("Contrasting ratings within the same topic (use book-level cues, not category alone):")
        for contrast in profile.rating_contrasts:
            liked_other_topics = [
                topic
                for topic in contrast.liked.topics
                if topic.casefold() != contrast.topic.casefold()
            ]
            disliked_other_topics = [
                topic
                for topic in contrast.disliked.topics
                if topic.casefold() != contrast.topic.casefold()
            ]
            if liked_other_topics or disliked_other_topics:
                distinction = (
                    "available extra labels: higher-rated="
                    f"{', '.join(liked_other_topics) or 'none'}; lower-rated="
                    f"{', '.join(disliked_other_topics) or 'none'}"
                )
            else:
                distinction = "available topic labels are the same, so they do not explain the rating gap"
            lines.append(
                f"- {contrast.topic}: {_clean(contrast.liked.title, 52)} "
                f"({contrast.liked.rating:.1f}★) vs {_clean(contrast.disliked.title, 52)} "
                f"({contrast.disliked.rating:.1f}★); {distinction}."
            )
    if profile.counterexamples:
        lines.append("Counterexamples to broad topic assumptions:")
        for counterexample in profile.counterexamples:
            lines.append(
                f"- {_clean(counterexample.evidence.title, 52)} was rated "
                f"{counterexample.evidence.rating:.1f}★ despite matching {counterexample.topic}."
            )
    lines.append(
        "These are preference clues, not demographic facts. Do not infer sensitive traits or treat a topic as a guarantee."
    )
    return "\n".join(lines)


def _normalized_author(value: Any) -> str:
    return " ".join(str(value or "").casefold().split())


def _candidate_terms(item: Mapping[str, Any]) -> tuple[tuple[str, ...], ...]:
    """Keep cue order so multiword topic matches require an exact phrase."""
    sequences = [
        _normalized_tokens(item.get("title")),
        *(_normalized_tokens(topic) for topic in _topics(item)),
        _normalized_tokens(item.get("description")),
    ]
    return tuple(sequence for sequence in sequences if sequence)


def _contains_phrase(sequence: Sequence[str], phrase: Sequence[str]) -> bool:
    width = len(phrase)
    return bool(width) and any(
        tuple(sequence[index : index + width]) == tuple(phrase)
        for index in range(len(sequence) - width + 1)
    )


def _topic_overlap(
    topics: Sequence[str], terms: Sequence[Sequence[str]]
) -> tuple[str, ...]:
    matched = []
    for topic in topics:
        words = _normalized_tokens(topic)
        if words and any(_contains_phrase(sequence, words) for sequence in terms):
            matched.append(topic)
    return tuple(matched)


def _format_evidence(entry: Evidence) -> str:
    if entry.kind == "rating":
        decision = f"rated {entry.rating:.1f}★"
    else:
        decision = "saved" if entry.saved else "rejected"
    title = _clean(entry.title, MAX_EVIDENCE_TITLE_CHARS) or "untitled book"
    author = f", by {_clean(entry.author, 42)}" if entry.author else ""
    topics = f" [{', '.join(entry.topics[:2])}]" if entry.topics else ""
    return f"{decision}: {title}{author}{topics}"


def select_candidate_evidence(
    profile: ReaderTasteProfile, candidate: Mapping[str, Any]
) -> CandidateEvidence:
    """Select a few relevant precedents, using more context for unfamiliar items."""
    terms = _candidate_terms(candidate)
    term_words = {word for sequence in terms for word in sequence}
    author = _normalized_author(candidate.get("author"))
    matched_topics = tuple(
        interest.label
        for interest in profile.interests
        if _topic_overlap((interest.label,), terms)
    )
    relevant: list[tuple[float, Evidence]] = []
    for evidence in (*profile.rated_evidence, *profile.decision_evidence):
        overlap = _topic_overlap(evidence.topics, terms)
        exact_author = bool(author and _normalized_author(evidence.author) == author)
        cue_overlap = len(set(_title_cues(evidence.title)).intersection(term_words))
        score = 3.0 * len(overlap) + (4.0 if exact_author else 0.0) + min(cue_overlap, 2) * 0.35
        if score:
            relevant.append((score, evidence))
    relevant.sort(
        key=lambda pair: (
            -pair[0],
            0 if pair[1].kind == "rating" and pair[1].rating and pair[1].rating >= 4 else 1,
            pair[1].order,
        )
    )
    strong_match = bool(matched_topics) and any(
        interest.label in matched_topics
        and (interest.rating_count >= 4 or interest.save_count >= 6)
        for interest in profile.interests
    )
    familiar_author = any(
        author and _normalized_author(evidence.author) == author
        for evidence in (*profile.rated_evidence, *profile.decision_evidence)
    )
    uncertainty = 0.2 if strong_match or familiar_author else 0.8
    if not profile.interests or profile.rated_count < 10:
        uncertainty = max(uncertainty, 0.85)
    limit = MAX_EVIDENCE_PER_BOOK if uncertainty >= 0.5 else 2
    ranked = [evidence for _, evidence in relevant]
    selected: list[Evidence] = []
    # Preserve a positive and a negative precedent when both are relevant.
    # Saved/rejected decisions count alongside high/low ratings here.
    for predicate in (
        lambda evidence: evidence.kind == "rating" and evidence.rating is not None and evidence.rating >= 4.0,
        lambda evidence: evidence.kind == "rating" and evidence.rating is not None and evidence.rating <= 2.5,
    ):
        example = next((item for item in ranked if predicate(item)), None)
        if example is not None and example not in selected:
            selected.append(example)
    positive_present = any(
        (item.kind == "rating" and item.rating is not None and item.rating >= 4.0)
        or (item.kind == "decision" and item.saved is True)
        for item in selected
    )
    negative_present = any(
        (item.kind == "rating" and item.rating is not None and item.rating <= 2.5)
        or (item.kind == "decision" and item.saved is False)
        for item in selected
    )
    if len(selected) < min(2, limit):
        decision_order = (False, True) if positive_present else (True, False)
        for saved in decision_order:
            if len(selected) >= min(2, limit):
                break
            if saved and positive_present or not saved and negative_present:
                continue
            example = next(
                (
                    item
                    for item in ranked
                    if item.kind == "decision" and item.saved is saved
                ),
                None,
            )
            if example is not None and example not in selected:
                selected.append(example)
    for evidence in ranked:
        if evidence not in selected:
            selected.append(evidence)
        if len(selected) >= limit:
            break
    preferred = selected[:limit]
    lines = tuple(_format_evidence(entry) for entry in preferred)
    # Both inline and shared requests should start with the same contrast.
    # Keep the remaining matches available to fill gaps in the shared table.
    ordered_evidence = (*preferred, *(item for item in ranked if item not in preferred))
    return CandidateEvidence(lines, uncertainty, matched_topics, ordered_evidence)


def context_for_books(
    profile: ReaderTasteProfile, books: Sequence[Mapping[str, Any]]
) -> tuple[CandidateEvidence, ...]:
    """Allocate a strict shared prompt-context budget evenly across books."""
    contexts = [select_candidate_evidence(profile, book) for book in books]
    if not contexts:
        return ()
    # Give every candidate an equal slice before spending any unused room.
    share, extra = divmod(MAX_CONTEXT_CHARS, len(contexts))
    output: list[CandidateEvidence] = []
    for index, context in enumerate(contexts):
        allowance = share + (1 if index < extra else 0)
        lines: list[str] = []
        spent = 0
        for line in context.lines:
            cost = len(line) + 1
            available = allowance - spent
            if cost <= available:
                lines.append(line)
                spent += cost
                continue
            if not lines and available > 2:
                lines.append(line[: available - 2].rstrip() + "…")
                spent = available
            break
        output.append(
            CandidateEvidence(tuple(lines), context.uncertainty, context.matched_topics)
        )
    return tuple(output)


def shared_context_for_books(
    profile: ReaderTasteProfile, books: Sequence[Mapping[str, Any]]
) -> tuple[tuple[CandidateEvidence, ...], str]:
    """Render relevant examples once and refer to them by ID for large batches."""
    selected_contexts = tuple(select_candidate_evidence(profile, book) for book in books)
    # Keep a compact contrast for each candidate, then cover any relevant rating
    # and decision outcomes the first two examples did not include anywhere in
    # the batch. Added examples stay attached to a candidate they match.
    chosen = [list(context.evidence[:2]) for context in selected_contexts]
    outcome_predicates = (
        lambda entry: entry.kind == "rating" and entry.rating is not None and entry.rating >= 4.0,
        lambda entry: entry.kind == "rating" and entry.rating is not None and entry.rating <= 2.5,
        lambda entry: entry.kind == "decision" and entry.saved is True,
        lambda entry: entry.kind == "decision" and entry.saved is False,
    )
    for predicate in outcome_predicates:
        if any(predicate(entry) for entries in chosen for entry in entries):
            continue
        match = next(
            (
                (index, entry)
                for index, context in enumerate(selected_contexts)
                for entry in context.evidence
                if predicate(entry)
            ),
            None,
        )
        if match is not None:
            index, entry = match
            if entry not in chosen[index]:
                chosen[index].append(entry)

    def render() -> tuple[tuple[CandidateEvidence, ...], str]:
        evidence_order: list[Evidence] = []
        evidence_ids: dict[Evidence, str] = {}
        per_book: list[tuple[Evidence, ...]] = []
        for entries in chosen:
            refs = []
            for entry in entries:
                if entry not in evidence_ids:
                    evidence_order.append(entry)
                    evidence_ids[entry] = f"E{len(evidence_order)}"
                refs.append(entry)
            per_book.append(tuple(refs))

        def references_for(book, entries):
            if not entries:
                return ()
            author = _normalized_author(book.get("author"))
            ids = [
                evidence_ids[entry] + ("*" if author and _normalized_author(entry.author) == author else "")
                for entry in entries
            ]
            return ("Examples: " + ",".join(ids),)

        references = tuple(
            CandidateEvidence(
                references_for(book, entries), context.uncertainty, context.matched_topics, entries,
            )
            for book, context, entries in zip(books, selected_contexts, per_book, strict=True)
        )
        prefixes: list[str] = []
        topics: list[str] = []
        titles: list[str] = []
        for entry in evidence_order:
            if entry.kind == "rating":
                status = f"{entry.rating:g}★"
            else:
                status = "saved" if entry.saved else "rejected"
            topic = _clean(entry.topics[0], 18) if entry.topics else ""
            topics.append(f" [{topic}]" if topic else "")
            prefixes.append(f"{evidence_ids[entry]} {status}: ")
            titles.append(_clean(entry.title, MAX_EVIDENCE_TITLE_CHARS) or "untitled")

        table_header = (
            "SHARED READER EXAMPLES (rating or past decision, title, optional [topic]). "
            "Use only the IDs listed for each candidate. An asterisk after an ID means the same author.\n"
        )
        title_caps = [min(len(title), 20) for title in titles]

        def compose() -> str:
            table_rows = [
                prefix + (title[:cap - 1] + "…" if cap < len(title) else title) + topic
                for prefix, title, cap, topic in zip(prefixes, titles, title_caps, topics, strict=True)
            ]
            return table_header + "\n".join(table_rows) if table_rows else ""

        rendered = compose()
        # Preserve the per-book mapping and selected evidence. Spend remaining room
        # across titles evenly so earlier candidates do not get longer examples.
        reference_chars = sum(
            len(line) + 1 for context in references for line in context.lines
        )
        remaining = MAX_CONTEXT_CHARS - len(rendered) - reference_chars
        if remaining < 0:
            # Keep the contrast and enough of each title to identify it before
            # spending space on optional topics for unusually diverse batches.
            remaining += sum(map(len, topics))
            topics = [""] * len(titles)
        while remaining > 0:
            changed = False
            for index, title in enumerate(titles):
                if title_caps[index] < len(title):
                    title_caps[index] += 1
                    remaining -= 1
                    changed = True
                    if remaining == 0:
                        break
            if not changed:
                break
        return references, compose()

    contexts, rendered = render()
    # A 100-book request has ample space for two compact examples per book. If a
    # caller supplies an unusually large batch, remove second examples uniformly
    # before dropping any book's primary relevant example.
    while (
        len(rendered)
        + sum(len(line) + 1 for context in contexts for line in context.lines)
        > MAX_CONTEXT_CHARS
        and any(len(entries) > 1 for entries in chosen)
    ):
        for entries in chosen:
            if len(entries) > 1:
                entries.pop()
        contexts, rendered = render()
    if (
        len(rendered)
        + sum(len(line) + 1 for context in contexts for line in context.lines)
        > MAX_CONTEXT_CHARS
    ):
        chosen = [[] for _ in chosen]
        contexts = context_for_books(profile, books)
        rendered = ""
    return contexts, rendered


def adaptive_output_tokens(contexts: Sequence[CandidateEvidence]) -> int:
    """Bound output allowance to JSON needs, with a little headroom for ambiguity."""
    ambiguous = sum(context.uncertainty >= 0.5 for context in contexts)
    return min(16_000, 8_192 + 80 * len(contexts) + 12 * ambiguous)
