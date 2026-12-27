"""Disjoint public review histories for the catalog confidence study."""

from __future__ import annotations

from collections import Counter
import heapq
import random

from afterword_engine.identity import BookRowIdentityMatcher
from evaluate_long_discovery import V5_CUTOFF
from evaluate_reader_ranking import DAY_MS, _distinct_works, _mixed_pool, amazon_phase, bookcrossing
from evaluate_topic_transfer import _events, cohort
from goodbooks_data import reader_key
from reader_model_data import (
    AMAZON_UNFILTERED, CUTOFF, KINDLE, PHASES, Trial, _catalog, _groups, _review_metadata,
)

BLOCK = 16
COLD_BLOCK = 20
SHORTLIST = 30_000
COHORTS = ("books", "kindle", "long", "cold-books", "cold-kindle", "crossing")


def eligible(records, group):
    """Exclude whole accounts before joining the catalog or evaluating ratings."""
    if group not in COHORTS or group == "crossing":
        raise ValueError("Unknown population")
    size = len(records)
    if group.startswith("cold-"):
        if size != 5:
            return None
    elif group == "long":
        if size < 49:
            return None
    elif not 18 <= size < 49:
        return None

    events = sorted(_events(records), key=lambda e: (e[0], reader_key(e[1])))
    if group.startswith("cold-"):
        days = [event[0] // DAY_MS for event in events]
        if len({key for _, key, _ in events}) != 5 or not days[2] < days[3] < days[4]:
            return None
    elif group == "long":
        # Reserve every possible member of earlier Kindle studies even
        # before checking catalog matches and inventory restrictions.
        for cutoff, minimum in ((V5_CUTOFF, 24), (CUTOFF, 8)):
            earlier = sum(t < cutoff for t, _, _ in events)
            if earlier >= 25 and size - earlier >= minimum:
                return None
        if cohort(records, set()) is not None:
            return None
    else:
        earlier = sum(t < CUTOFF for t, _, _ in events)
        if not earlier or (earlier >= 10 and size - earlier >= 8):
            return None
    return events


def _histories(directory, group, phase):
    if group not in COHORTS or phase not in PHASES:
        raise ValueError("Invalid study population or partition")
    cold = group.startswith("cold-")
    kindle = group in {"kindle", "long", "cold-kindle"}
    excluded = set()
    for name in ("Books.csv.gz", AMAZON_UNFILTERED):
        minimum = 6 if cold else 49
        excluded.update(k for k, records in _groups(directory / name) if len(records) >= minimum)
    if not kindle:
        minimum = 5 if cold else 6
        excluded.update(k for k, records in _groups(directory / KINDLE) if len(records) >= minimum)
    for identifier, records in _groups(directory / (KINDLE if kindle else AMAZON_UNFILTERED)):
        if len(records) < 5 or identifier in excluded:
            continue
        key = identifier.decode("ascii")
        if amazon_phase(key) == phase and (events := eligible(records, group)) is not None:
            yield reader_key(key), events


def _paired(trials):
    """Every reader in a cold block receives the same 40 works."""
    pool = sorted((k for _, _, _, future in trials for _, k, _ in future), key=reader_key)
    return [Trial(history, future, pool) for _, _, history, future in trials]


def _cold_blocks(eligible_readers, catalog, counts):
    used, prior = BookRowIdentityMatcher(), BookRowIdentityMatcher()
    block = []
    for row in eligible_readers:
        _, _, history, future = row
        if (any(used.matches(catalog[k]) for _, k, _ in history + future)
                or any(prior.matches(catalog[k]) for _, k, _ in future)):
            counts["cross_reader_collision"] += 1
            continue
        for _, key, _ in future:
            used.add(catalog[key])
        for _, key, _ in history:
            prior.add(catalog[key])
        block.append(row)
        if len(block) == COLD_BLOCK:
            yield from _paired(block)
            block = []
            used, prior = BookRowIdentityMatcher(), BookRowIdentityMatcher()
    counts["excluded_tail"] = len(block)


def _mixed_blocks(eligible_readers, catalog, counts):
    counts["excluded_tail"] = len(eligible_readers) % BLOCK
    for start in range(0, len(eligible_readers) - BLOCK + 1, BLOCK):
        block = eligible_readers[start:start + BLOCK]
        population = [k for _, _, _, future in block for _, k, _ in future]
        rng = random.Random(994 + start)
        for _, _, history, future in block:
            target = sorted(future, key=lambda e: reader_key(e[1]))
            pool = _mixed_pool(history, target, catalog, population, rng, extra=32)
            yield Trial(history, target, pool)


def split_history(events, catalog, group):
    works = _distinct_works(events, catalog)
    if group.startswith("cold-"):
        return (works[:3], works[3:]) if len(works) == 5 else None
    if len(works) < 18:
        return None
    boundary = max(25, len(works) - 24) if group == "long" else max(10, len(works) // 2)
    while (group != "crossing" and boundary < len(works)
           and works[boundary - 1][0] // DAY_MS == works[boundary][0] // DAY_MS):
        boundary += 1
    return (works[:boundary], works[boundary:]) if len(works) - boundary >= 8 else None


def prepare(histories, catalog, group):
    eligible_readers = []
    for identifier, events in histories:
        selected = split_history(events, catalog, group)
        if selected is not None:
            history, future = selected
            eligible_readers.append((future[0][0], identifier, history, future))
    eligible_readers.sort()
    counts = Counter(selected=len(histories), usable=len(eligible_readers))
    blocks = _cold_blocks if group.startswith("cold-") else _mixed_blocks
    trials = list(blocks(eligible_readers, catalog, counts))
    counts["readers"] = len(trials)
    return trials, counts


def load(directory, group, phase):
    if group not in COHORTS or phase not in PHASES:
        raise ValueError("Unknown evaluation")
    if group == "crossing":
        selected, catalog = bookcrossing(directory, phase, shorter=True)
        trials, counts = prepare(list(enumerate(selected)), catalog, group)
        return trials, catalog, counts
    metadata = _review_metadata(directory, group in {"kindle", "long", "cold-kindle"})
    raw = _histories(directory, group, phase)
    histories = heapq.nsmallest(SHORTLIST, raw) if group.startswith("cold-") else list(raw)
    catalog = _catalog(metadata, {k for _, events in histories for _, k, _ in events})
    trials, counts = prepare(histories, catalog, group)
    return trials, catalog, counts
