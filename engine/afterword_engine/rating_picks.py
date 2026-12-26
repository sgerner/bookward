"""Retrieve unseen books locally, before requesting any catalog enrichment."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Callable, Mapping, Sequence
from functools import lru_cache
import hashlib
import json
import re
from typing import Any

import numpy as np

from .book_reference import BookReference, ReaderProjection, REFERENCE_SHA256
from .database import (
    content_warning_mode, content_warning_terms_list, is_book_author_muted, is_book_genre_muted,
    is_book_series_muted, matched_content_warnings, muted_author_keys, muted_genre_keys,
    muted_series_list, private_settings,
)
from .identity import (
    ReadIdentityIndex, book_identity, book_row_author_identity_keys_readonly,
    book_row_exact_and_prefix_match_keys, candidate_quality_identity_projection,
    extract_series_info, is_series_starter_volume,
)
from .quality import _projected_verified_identity_row, intrinsic_local_rejection_flags
from .ranking import _single_thread_blas
from .read_profile import ReadProfile, prepare_read_profile
from .subjects import preference_subjects, resolve_subject_label

PICK_LIMIT = 20
# A single title can name both a subseries starter and a later volume
# in the parent series. The catalog badge only needs one of those numbers.
_VOLUME_MARKERS = re.compile(r"(?:#\s*|\b(?:book|volume|vol\.?|part)\s+)(\d+(?:\.\d+)?)", re.I)
_COLLECTED_VOLUMES = re.compile(r"\b(?:duology|trilogy|tetralogy|quartet|quintet)(?:$|:| in\b)", re.I)


def _preview_prefixes(book: Mapping[str, Any]) -> set[tuple[str, ...]]:
    # A backlist can safely skip a possible duplicate without linking two
    # library records. Catch distinctive short titles with lengthy subtitles
    # (e.g. Freakonomics) only when the contributor is unambiguous.
    title = str(book["title"] or "")
    head, separator, tail = title.partition(":")
    if not separator or len(head.strip()) < 8:
        return set()
    words = tail.split(maxsplit=3)
    if len(words) != 4 or words[0].casefold() not in {"a", "an", "the"}:
        return set()
    if len(book_row_author_identity_keys_readonly(book)) != 1:
        return set()
    if any(not is_series_starter_volume(n) for n in _VOLUME_MARKERS.findall(title)):
        return set()
    exact, _ = book_row_exact_and_prefix_match_keys({"title": head, "author": book["author"]})
    return exact


def preview_matcher(rows: Sequence[Mapping[str, Any]]) -> Callable[[dict[str, Any]], bool]:
    """Match shorter editions in either direction, never two different subtitles."""
    known = ReadIdentityIndex.from_reads(rows)
    prefixes = {key for row in rows for key in _preview_prefixes(row)}

    def matches(item: dict[str, Any]) -> bool:
        exact, prefix = book_row_exact_and_prefix_match_keys(item)
        return (
            known.matches(item, candidate_keys=(exact, prefix))
            or bool(exact & prefixes)
            or bool(_preview_prefixes(item) & known.exact_match_keys)
        )

    return matches


@lru_cache(maxsize=1)
def _indexes(reference: BookReference) -> tuple[dict[str, np.ndarray], dict[str, np.ndarray], np.ndarray]:
    authors: dict[str, list[int]] = defaultdict(list)
    topics: dict[str, list[int]] = defaultdict(list)
    lengths = np.zeros(len(reference.books))
    for i, book in enumerate(reference.books):
        authors[book.identity.rpartition("\x1f")[2]].append(i)
        labels = preference_subjects(book.subjects)
        for key in labels:
            topics[key].append(i)
        if "nonfiction" in book.subjects:
            topics["nonfiction"].append(i)
        lengths[i] = len(labels) + ("nonfiction" in book.subjects)
    return (
        {key: np.array(rows) for key, rows in authors.items()},
        {key: np.array(rows) for key, rows in topics.items()},
        np.sqrt(np.maximum(lengths, 1)),
    )


def _retrieval_scores(profile: ReadProfile, reference: BookReference) -> np.ndarray | None:
    """Combine affinity for prior choices with predicted enjoyment and support."""
    ratings = profile.rating_values
    if not np.any(ratings >= 3.5):
        return None
    authors, topics, topic_norms = _indexes(reference)
    mean = float(ratings.mean())
    reader = ReaderProjection.from_history(reference, profile.history_identities, ratings)
    observed = reader.ratings
    size = len(reference.books)
    if reader.affinity is not None:
        affinity = reader.affinity.score(reference, slice(size))
        # With just one favorite, popular titles can crowd out close matches.
        # Normalize the overlap so a long list of tags is not an advantage.
        liked = reader.indices[observed >= 3.5]
        if len(liked) == 1 and liked[0] < size:
            seed = reference.books[liked[0]]
            shared = np.zeros(size)
            for key in preference_subjects(seed.subjects):
                shared[topics[key]] += 1
            affinity += 0.08 * (reference.choice[:size] @ reference.choice[liked[0]] + (shared > 0))
            if "nonfiction" in seed.subjects:
                shared[topics["nonfiction"]] += 1
                affinity[topics["nonfiction"]] += 0.13
            affinity += 0.13 * shared / (topic_norms[liked[0]] * topic_norms)
    else:
        # A newer or less widely read author may be entirely absent. In
        # that case require a shared, verified interest before suggesting a work.
        affinity = np.zeros(size)
        if profile.preferences is not None:
            for i, keys in enumerate(profile.preferences.subjects):
                for key in keys:
                    matches = topics.get(key)
                    if matches is not None:
                        if ratings[i] >= 3.5:
                            affinity[matches] += 1 / np.sqrt(len(keys))
                        elif ratings[i] <= 2.5:
                            affinity[matches] -= 1 / np.sqrt(len(keys))
        if not np.any(affinity > 0):
            return None
        affinity = np.where(affinity > 0, 0.4 * np.log1p(np.maximum(0, affinity)), -np.inf)
    # Rely less on popularity as the reader supplies more evidence. It never
    # enters the Discover score. Penalize likely dislikes more than equally
    # strong positive predictions contribute to the shortlist.
    popularity = 0.13 / np.sqrt(1 + min(len(observed), 100) / 100)
    prediction = reader.estimate(slice(size))
    scores = affinity + popularity * np.log(reference.counts) + np.where(
        prediction < 0, 0.6 * prediction, 0.25 * prediction
    )
    for author, indices in profile.author_history_indices.items():
        positions = authors.get(author)
        if positions is None:
            continue
        values = ratings[list(indices)]
        if np.all(values <= 2.5):
            scores[positions] = -np.inf
            continue
        if np.any(values >= 3.5):
            scores[positions] += 0.15
        scores[positions] += 0.2 * (values - mean).sum() / (len(values) + 2)
    return scores


def suggest_books(
    profile: ReadProfile, reference: BookReference, *,
    eligible: Callable[[dict[str, Any]], bool], limit: int = PICK_LIMIT,
) -> list[dict[str, Any]]:
    """Return a reproducible, distinct-author shortlist with no known later volumes."""
    if limit <= 0:
        return []
    with _single_thread_blas():
        scores = _retrieval_scores(profile, reference)
    if scores is None:
        return []
    return select_books(reference, scores, eligible=eligible, limit=limit)


def select_books(
    reference: BookReference, scores: np.ndarray, *,
    eligible: Callable[[dict[str, Any]], bool], limit: int,
) -> list[dict[str, Any]]:
    """Apply the same work, series and diversity constraints to each retrieval policy."""
    picks: list[dict[str, Any]] = []
    seen_authors: set[str] = set()
    for index in np.argsort(-scores, kind="stable"):
        if len(picks) >= limit or not np.isfinite(scores[index]):
            break
        book = reference.books[index]
        if book.volume is not None and not is_series_starter_volume(book.volume):
            continue
        author = book.identity.rpartition("\x1f")[2]
        if author in seen_authors:
            continue
        if any(not is_series_starter_volume(n) for n in _VOLUME_MARKERS.findall(book.title)):
            continue
        if _COLLECTED_VOLUMES.search(extract_series_info(book.title).base_title):
            continue
        item = {"title": book.title, "author": book.author, "genres": list(book.subjects), "isbn13": book.isbn13}
        if intrinsic_local_rejection_flags(item) or not eligible(item):
            continue
        # Use the reference edition only to catch known books. Importers
        # verify their own editions through the usual catalog audit.
        item.pop("isbn13")
        # A newly flagged book needs another review, even if it still has
        # the same position in the reader's preview.
        reviewed = json.dumps([REFERENCE_SHA256, book.identity, item.get("matched_content_warnings", [])])
        item["key"] = hashlib.sha256(reviewed.encode()).hexdigest()[:20]
        seen_authors.add(author)
        picks.append(item)
    return picks


def _explain_picks(
    picks: list[dict[str, Any]], profile: ReadProfile, reference: BookReference,
    may_name: Callable[[dict[str, Any]], bool],
) -> None:
    """Show one checkable connection, never the private read row or its notes."""
    if not picks:
        return
    selected = {
        reference.works[book_identity(p["title"], p["author"])]: p for p in picks
    }
    linked: dict[int, tuple[float, str]] = {}
    topics: Counter[str] = Counter()
    for i in profile.positive_history_indices:
        labels = set(profile.preferences.subjects[i]) if profile.preferences is not None else set()
        seed = reference.works.get(profile.history_identities[i])
        if seed is not None:
            book = reference.books[seed]
            labels.update(preference_subjects(book.subjects))
            # Only use an actual positive link between two identified works.
            # An author-only match cannot establish which title was read.
            for dest, strength in zip(reference.links[seed], reference.strengths[seed], strict=True):
                if dest not in selected or strength <= linked.get(dest, (0, ""))[0]:
                    continue
                if not may_name({"title": book.title, "author": book.author, "genres": list(book.subjects)}):
                    break
                linked[int(dest)] = (float(strength), extract_series_info(book.title).base_title)
        topics.update(labels)

    for idx, pick in selected.items():
        author = reference.books[idx].identity.rpartition("\x1f")[2]
        ratings = [profile.rating_values[i] for i in profile.author_history_indices.get(author, ())]
        if ratings and max(ratings) >= 3.5:
            pick["reason"] = (
                "Your ratings for this author are mixed." if min(ratings) <= 2.5
                else "You rated another book by this author highly."
            )
        elif idx in linked and linked[idx][1]:
            pick["reason"] = f'Linked to “{linked[idx][1]}” through community ratings.'
        else:
            subjects = preference_subjects(pick["genres"])
            shared = max(subjects, key=lambda key: topics[key], default="")
            pick["reason"] = (
                f'Shares the “{resolve_subject_label(subjects[shared])}” tag with a favorite.'
                if topics[shared] else ""
            )


def rating_picks(
    connection: Any, reference: BookReference, reads: Sequence[Mapping[str, Any]], *,
    limit: int = PICK_LIMIT,
) -> list[dict[str, Any]]:
    """Respect the active profile's entire library, catalog, shelves and Discover mutes."""
    from .ingestion import attach_verified_read_subjects

    rated = [dict(r) for r in reads if not r.get("exclude_from_recommendations") and r.get("rating")]
    attach_verified_read_subjects(connection, rated)
    # Only the deduplicated ratings and identities are needed. An inert
    # column lets us reuse the same profile builder without an embedding call.
    profile = prepare_read_profile(rated, [(0.0,)] * len(rated), retain_full_rows=False)
    projection = candidate_quality_identity_projection(connection)
    candidates = connection.execute(
        f"SELECT c.title,c.author,c.isbn13,c.isbn10,c.source_url,{projection} "
        "FROM candidates c LEFT JOIN candidate_quality q ON q.candidate_id=c.id"
    )
    known = preview_matcher([
        *reads,
        *(_projected_verified_identity_row(dict(row)) for row in candidates),
        *connection.execute("SELECT title, author, additional_authors, isbn FROM goodreads_shelf_items"),
    ])
    private = private_settings(connection)
    authors = muted_author_keys(connection=connection, private=private)
    series = muted_series_list(connection=connection, private=private)
    genres = muted_genre_keys(connection=connection, private=private)
    terms = content_warning_terms_list(connection=connection, private=private)
    hide_warnings = content_warning_mode(connection=connection, private=private) == "hide"

    def muted(item: dict[str, Any]) -> bool:
        return (
            is_book_author_muted(item, authors)
            or is_book_series_muted(item, series)
            or is_book_genre_muted(item, genres)
        )

    def warning_labels(item: dict[str, Any]) -> list[str]:
        # No synopsis is available before import. Check the visible title
        # as well as all of the known topics, including for supporting reads.
        return matched_content_warnings({**item, "description": item["title"]}, terms)

    def eligible(item: dict[str, Any]) -> bool:
        if known(item) or muted(item):
            return False
        warnings = warning_labels(item)
        if warnings and hide_warnings:
            return False
        item["matched_content_warnings"] = warnings
        return True

    picks = suggest_books(profile, reference, eligible=eligible, limit=limit)

    def may_name(item: dict[str, Any]) -> bool:
        return not muted(item) and not warning_labels(item)

    _explain_picks(picks, profile, reference, may_name)
    return picks
