"""Disjoint short-history public review trials for an offline semantic study.

A block contains twelve readers, each with four later judgments in the same
48-work pool. Selection uses raw event counts and timestamps before joining
catalog metadata; neither ratings nor model scores select the pool.
"""
from __future__ import annotations

from collections import Counter
import heapq
from pathlib import Path

from afterword_engine.identity import BookRowIdentityMatcher
from evaluate_reader_ranking import DAY_MS, _distinct_works, amazon_phase
from evaluate_topic_transfer import _events
from goodbooks_data import reader_key
from reader_model_data import (
    AMAZON_UNFILTERED, CUTOFF, KINDLE, PHASES, START, Catalog, Event, Trial,
    _catalog, _groups, _review_metadata,
)

BLOCK = 12
TARGETS = 4
POPULATIONS = ("books", "kindle")


def eligible(records: list[bytes], *, minimum: int = 10) -> list[Event] | None:
    """Apply the development sampler's raw-event and previous-study guards."""
    if not minimum <= len(records) < 18:
        return None
    events = sorted(_events(records), key=lambda event: (event[0], reader_key(event[1])))
    earlier = sum(t < CUTOFF for t, _, _ in events)
    # Recent-reader trials require no pre-2020 events. Light-reader trials
    # require at least five before and at least one after the cutoff.
    if not earlier or 5 <= earlier < len(events):
        return None
    return events


def _cross_exclusions(directory: Path, *, kindle: bool, counts: Counter[str]) -> set[bytes]:
    """Reserve larger Books accounts and, for Books, qualifying Kindle accounts."""
    excluded: set[bytes] = set()
    for name, label in (("Books.csv.gz", "filtered_books"),
                        (AMAZON_UNFILTERED, "unfiltered_books"), (KINDLE, "kindle")):
        if kindle and name == KINDLE:
            continue
        minimum = 6 if name == KINDLE else 18
        for key, records in _groups(directory / name):
            if len(records) >= minimum:
                counts[f"excluded_accounts_{label}"] += 1
                excluded.add(key)
    counts["excluded_accounts_union"] = len(excluded)
    return excluded


def _histories(directory: Path, population: str, phase: str, counts: Counter[str]):
    """Yield the same hashed identifiers and events as the development sampler."""
    if population not in POPULATIONS or phase not in PHASES:
        raise ValueError("Invalid study population or partition")
    kindle = population == "kindle"
    excluded = _cross_exclusions(directory, kindle=kindle, counts=counts)
    for identifier, records in _groups(directory / (KINDLE if kindle else AMAZON_UNFILTERED)):
        counts["source_accounts"] += 1
        if not 10 <= len(records) < 18:
            counts["excluded_raw_size"] += 1
            continue
        if identifier in excluded:
            counts["excluded_cross_account"] += 1
            continue
        name = identifier.decode("ascii")
        if amazon_phase(name) != phase:
            counts["excluded_phase"] += 1
            continue
        events = eligible(records)
        if events is None:
            counts["excluded_prior_study"] += 1
            continue
        counts["eligible_raw_readers"] += 1
        yield reader_key(name), events


def _medium_histories(directory: Path, population: str, phase: str, counts: Counter[str]):
    """Find a separate 14–24 history sample outside previous study populations."""
    kindle = population == "kindle"
    source = directory / (KINDLE if kindle else AMAZON_UNFILTERED)
    selected = {}
    for identifier, records in _groups(source):
        counts["source_accounts"] += 1
        if not 18 <= len(records) <= 28:
            counts["excluded_raw_size"] += 1
            continue
        if amazon_phase(identifier.decode("ascii")) != phase:
            counts["excluded_phase"] += 1
            continue
        events = _events(records)
        earlier = sum(t < CUTOFF for t, _, _ in events)
        # These raw counts excluded the account from the sparse study.
        if earlier < 10 or len(events) - earlier < 8:
            counts["excluded_prior_study"] += 1
        else:
            selected[identifier] = events

    other = AMAZON_UNFILTERED if kindle else KINDLE
    for filename, minimum in (("Books.csv.gz", 49), (other, 5)):
        for identifier, records in _groups(directory / filename):
            if identifier in selected and len(records) >= minimum:
                del selected[identifier]
                counts["excluded_cross_account"] += 1

    # The earlier ten-book test required eight later works reviewed in
    # 2019. Look across all accounts, keeping membership only for needed
    # keys. Exclude on raw events, before any identity or metadata join.
    needed = {key.encode("ascii") for events in selected.values() for t, key, _ in events if t >= CUTOFF}
    inventory = set()
    for _, records in _groups(source):
        for record in records:
            _, key, _, stamp = record.split(b",")
            if key in needed and START <= int(stamp) < CUTOFF:
                inventory.add(key.decode("ascii"))
    for identifier, events in selected.items():
        if sum(t >= CUTOFF and key in inventory for t, key, _ in events) >= 8:
            counts["excluded_earlier_inventory"] += 1
            continue
        counts["eligible_raw_readers"] += 1
        yield reader_key(identifier.decode("ascii")), sorted(events, key=lambda event: (event[0], reader_key(event[1])))


def prepare(
    histories: list[tuple[bytes, list[Event]]], catalog: Catalog, *, minimum: int = 10,
    block_size: int = BLOCK, targets: int = TARGETS, timed: bool = True,
):
    """Build complete blocks using the development sampler's greedy order."""
    if block_size < 2 or targets < 1 or minimum <= targets:
        raise ValueError("Expected multiple readers and a nonempty history and target set")
    counts: Counter[str] = Counter({
        "selected_raw_readers": len(histories),
        "excluded_insufficient_distinct": 0,
        "excluded_same_day_boundary": 0,
        "excluded_cross_reader_collision": 0,
    })
    readers = []
    for identifier, events in histories:
        distinct = _distinct_works(events, catalog)
        if len(distinct) < minimum:
            counts["excluded_insufficient_distinct"] += 1
            continue
        if timed and distinct[-targets - 1][0] // DAY_MS >= distinct[-targets][0] // DAY_MS:
            counts["excluded_same_day_boundary"] += 1
            continue
        readers.append((distinct[-targets][0], identifier, distinct[:-targets], distinct[-targets:]))
    readers.sort()
    counts["usable_readers"] = len(readers)
    used, prior = BookRowIdentityMatcher(), BookRowIdentityMatcher()
    block = []
    trials = []
    for _, _, history, future in readers:
        if (any(used.matches(catalog[key]) for _, key, _ in history + future)
                or any(prior.matches(catalog[key]) for _, key, _ in future)):
            counts["excluded_cross_reader_collision"] += 1
            continue
        for _, key, _ in history:
            prior.add(catalog[key])
        for _, key, _ in future:
            used.add(catalog[key])
        block.append((history, future))
        if len(block) == block_size:
            pool = sorted((key for _, target in block for _, key, _ in target), key=reader_key)
            trials.extend(Trial(history, target, pool) for history, target in block)
            block = []
            used, prior = BookRowIdentityMatcher(), BookRowIdentityMatcher()
    counts["excluded_incomplete_block"] = len(block)
    counts["selected_blocks"] = len(trials) // block_size
    counts["selected_readers"] = len(trials)
    counts["choices_per_pool"] = block_size * targets
    return trials, counts


def load(directory: Path, population: str, phase: str, *, raw_limit: int = 0, medium: bool = False):
    """Return trials, their catalog, and counts from pinned offline inputs.

    ``directory`` is the Amazon release directory used by reader_model_data.
    A positive ``raw_limit`` keeps the lowest reader hashes *before* metadata
    lookup and block construction, as in the development sampler. Zero keeps
    every eligible raw account; the limit is not a target number of trials.
    """
    if population not in POPULATIONS or phase not in PHASES or raw_limit < 0:
        raise ValueError("Invalid study population, partition, or raw limit")
    directory = Path(directory)
    metadata = _review_metadata(directory, population == "kindle")
    counts: Counter[str] = Counter(dict.fromkeys((
        "source_accounts", "excluded_raw_size", "excluded_cross_account",
        "excluded_phase", "excluded_prior_study", "eligible_raw_readers",
    ), 0))
    group = _medium_histories if medium else _histories
    raw = group(directory, population, phase, counts)
    histories = heapq.nsmallest(raw_limit, raw) if raw_limit else sorted(raw)
    counts["excluded_raw_limit"] = counts["eligible_raw_readers"] - len(histories)
    catalog = _catalog(metadata, {key for _, events in histories for _, key, _ in events})
    counts["catalog_records"] = len(catalog)
    trials, selection_counts = prepare(histories, catalog, minimum=18 if medium else 10)
    counts.update(selection_counts)
    needed = {key for trial in trials for key in trial.pool}
    needed.update(key for trial in trials for _, key, _ in trial.history)
    return trials, {key: catalog[key] for key in sorted(needed)}, dict(counts)
