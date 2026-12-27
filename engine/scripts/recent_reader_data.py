"""Match quarterly public review pools without using target ratings to select them."""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path
import random

from afterword_engine.identity import BookRowIdentityMatcher
from evaluate_reader_ranking import _distinct_works, amazon_phase
from goodbooks_data import reader_key
from reader_model_data import (
    AMAZON_UNFILTERED, CUTOFF, KINDLE, PHASES, Catalog, Event, Trial,
    _catalog, _groups, _review_metadata,
)

BLOCK = 40
DAY_MS = 86_400_000
LOOKBACK_MS = 180 * DAY_MS
POOL_SEED = 7123
BLOCK_SEED = 9187


def _quarter_start(year: int, quarter: int) -> int:
    return int(datetime(year, 1 + 3 * (quarter - 1), 1, tzinfo=UTC).timestamp() * 1000)


def _quarters(latest: int) -> tuple[list[tuple[int, int]], dict[str, int]]:
    """Use completed quarters and, when present, the partial 2023 third quarter."""
    boundaries = []
    year, quarter = 2021, 1
    partial = 0
    last_full = 0
    while True:
        start = _quarter_start(year, quarter)
        next_year, next_quarter = (year + 1, 1) if quarter == 4 else (year, quarter + 1)
        end = _quarter_start(next_year, next_quarter)
        if end <= latest:
            boundaries.append((start, end))
            last_full = year * 10 + quarter
        elif (year, quarter) == (2023, 3) and start <= latest < end:
            boundaries.append((start, end))
            partial = 1
            break
        else:
            break
        year, quarter = next_year, next_quarter
    return boundaries, {"last_full_quarter": last_full, "partial_2023_q3": partial}


def _cross_exclusions(directory: Path, *, kindle: bool) -> tuple[set[bytes], set[bytes]]:
    """Return previous-study readers and the extra mixed-Books exclusions."""
    excluded: set[bytes] = set()
    mixed_books: set[bytes] = set()
    for filename in ("Books.csv.gz", AMAZON_UNFILTERED) if kindle else ("Books.csv.gz",):
        for identifier, group in _groups(directory / filename):
            if len(group) >= 49:
                excluded.add(identifier)
            if kindle and len(group) >= 18:
                mixed_books.add(identifier)
    if not kindle:
        excluded.update(identifier for identifier, group in _groups(directory / KINDLE) if len(group) >= 6)
    return excluded, mixed_books


def _scan_category(path: Path, phase: str, excluded: set[bytes], mixed_books: set[bytes], *, kindle: bool):
    """Collect only eligible histories while finding global first observations."""
    first: dict[bytes, int] = {}
    histories: dict[str, list[Event]] = {}
    counts: Counter[str] = Counter()
    latest = 0
    for identifier, group in _groups(path):
        n = len(group)
        eligible = 6 <= n < 49 and identifier not in excluded
        if eligible and kindle and n < 18 and identifier in mixed_books:
            eligible = False
            counts["cross_study_excluded"] += 1
        if eligible:
            name = identifier.decode("ascii")
            eligible = amazon_phase(name) == phase
        events: list[Event] = []
        for row in group:
            _, key, rating, stamp = row.split(b",")
            when = int(stamp)
            previous = first.get(key)
            if previous is None or when < previous:
                first[key] = when
            latest = max(latest, when)
            if eligible:
                events.append((when, key.decode("ascii"), float(rating)))
        if eligible:
            if min(event[0] for event in events) < CUTOFF:
                counts["pre_2020_excluded"] += 1
            else:
                # Rating must never break timestamp ties or influence pool order.
                events.sort(key=lambda event: (event[0], reader_key(event[1])))
                histories[name] = events
    wanted = {key for events in histories.values() for _, key, _ in events}
    selected_first = {key: first[key.encode("ascii")] for key in wanted}
    counts["eligible_raw_readers"] = len(histories)
    counts["latest_observation_ms"] = latest
    return histories, selected_first, latest, counts


def _eligible_cases(histories, catalog, first_seen, quarters):
    """Choose the earliest qualifying quarter and one target for each reader."""
    cases = []
    counts: Counter[str] = Counter()
    for identifier, history in histories.items():
        distinct = _distinct_works(history, catalog)
        for start, end in quarters:
            prior = [event for event in distinct if event[0] < start]
            if len(prior) < 5:
                continue
            target = next((event for event in distinct if start <= event[0] < end
                           and start - LOOKBACK_MS <= first_seen.get(event[1], start) < start), None)
            if target is None:
                continue
            # A review earlier in the same quarter is already known to that
            # reader too. Treat equal-time other works conservatively as prior.
            # Retain alternate editions for these checks. One ISBN can link
            # two records even when their title/author strings don't agree.
            earlier = [
                event for event in history
                if event[0] <= target[0] and event[1] != target[1] and event[1] in catalog
            ]
            cases.append((start, identifier, prior[-5:], target, earlier))
            break
        else:
            counts["no_qualifying_boundary"] += 1
    counts["qualifying_readers"] = len(cases)
    return cases, counts


def _blocks(cases, catalog):
    """Greedily build disjoint, same-quarter groups with a single shared pool."""
    quarters = defaultdict(list)
    for start, identifier, history, target, earlier in cases:
        quarters[start].append((identifier, history, target, earlier))
    pool_rng = random.Random(POOL_SEED)
    blocks = []
    counts: Counter[str] = Counter(conflicting_readers=0, incomplete_readers=0)
    for start, cases_in_quarter in sorted(quarters.items()):
        cases_in_quarter.sort(key=lambda case: reader_key(case[0]))
        current = []
        target_matcher = BookRowIdentityMatcher()
        earlier_matcher = BookRowIdentityMatcher()
        for identifier, history, target, earlier in cases_in_quarter:
            book = catalog[target[1]]
            own_history = BookRowIdentityMatcher(catalog[event[1]] for event in earlier)
            if (target_matcher.matches(book) or earlier_matcher.matches(book)
                    or own_history.matches(book)
                    or any(own_history.matches(catalog[item[2][1]]) for item in current)):
                counts["conflicting_readers"] += 1
                continue
            current.append((identifier, history, target, earlier))
            target_matcher.add(book)
            for event in earlier:
                earlier_matcher.add(catalog[event[1]])
            if len(current) == BLOCK:
                pool = [item[2][1] for item in current]
                pool_rng.shuffle(pool)
                blocks.append([Trial(history, [target], list(pool)) for _, history, target, _ in current])
                current = []
                target_matcher = BookRowIdentityMatcher()
                earlier_matcher = BookRowIdentityMatcher()
        counts["incomplete_readers"] += len(current)
    counts["complete_blocks"] = len(blocks)
    return blocks, counts


def recent_trials(directory: Path, phase: str, *, kindle: bool, limit: int = 0) -> tuple[list[Trial], Catalog, dict[str, int]]:
    """Return reader-disjoint, fixed-pool trials and aggregate sampling diagnostics."""
    if phase not in PHASES or limit < 0 or limit % BLOCK:
        raise ValueError("Recent reader samples require a valid phase and whole blocks of 40")
    metadata = _review_metadata(directory, kindle)
    excluded, mixed_books = _cross_exclusions(directory, kindle=kindle)
    histories, first_seen, latest, counts = _scan_category(
        directory / (KINDLE if kindle else AMAZON_UNFILTERED), phase, excluded, mixed_books, kindle=kindle,
    )
    quarters, quarter_counts = _quarters(latest)
    counts.update(quarter_counts)
    del excluded, mixed_books
    catalog = _catalog(metadata, set(first_seen))
    cases, case_counts = _eligible_cases(histories, catalog, first_seen, quarters)
    del histories, first_seen
    counts.update(case_counts)
    blocks, block_counts = _blocks(cases, catalog)
    counts.update(block_counts)
    random.Random(BLOCK_SEED).shuffle(blocks)
    if limit:
        blocks = blocks[:limit // BLOCK]
    trials = [trial for block in blocks for trial in block]
    counts["selected_blocks"] = len(blocks)
    counts["selected_readers"] = len(trials)
    needed = {key for trial in trials for key in trial.pool}
    needed.update(key for trial in trials for _, key, _ in trial.history)
    return trials, {key: catalog[key] for key in sorted(needed)}, dict(counts)
