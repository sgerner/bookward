"""Offline, disjoint first-history trials from pinned public review releases."""
from __future__ import annotations

from collections import Counter
import heapq
from pathlib import Path

from evaluate_reader_ranking import DAY_MS, amazon_phase
from evaluate_topic_transfer import _events
from goodbooks_data import reader_key
from reader_model_data import AMAZON_UNFILTERED, KINDLE, PHASES, _catalog, _groups, _review_metadata
from semantic_reader_data import POPULATIONS, eligible, prepare

BLOCK = 20
SIZES = (3, 4, 5, 6)
RAW_CAPS = {"development": 48_000, "validation": 60_000, "test": 180_000}
DEVELOPMENT_KEEP = 12_000


class _Candidate:
    """Reverse the ordering so a bounded heap exposes the largest reader hash."""

    __slots__ = ("identifier", "key", "rows")

    def __init__(self, identifier, key, rows):
        self.identifier = identifier
        self.key = key
        self.rows = rows

    def __lt__(self, other):
        return (self.key, self.identifier) > (other.key, other.identifier)


def _eligible(rows):
    size = len(rows)
    days = sorted(int(row.rpartition(b",")[2]) // DAY_MS for row in rows)
    if size in (3, 4):
        return days[-3] < days[-2]
    if size == 5:
        return days[2] < days[3] == days[4]
    return days[2] < days[3] and eligible(rows, minimum=6) is not None


def load(directory: Path, population: str, phase: str, *, raw_limit: int = 0):
    """Return size panels and one catalog, using only offline pinned releases.

    The phase-specific hash cap is applied before cross-format exclusions. A
    development-only override can reduce that cap, never enlarge it.
    """
    if (population not in POPULATIONS or phase not in PHASES or raw_limit < 0
            or (raw_limit and (phase != "development" or raw_limit > RAW_CAPS[phase]))):
        raise ValueError("Invalid population, partition, or raw limit")
    directory = Path(directory)
    kindle = population == "kindle"
    metadata = _review_metadata(directory, kindle)
    source, other = (KINDLE, AMAZON_UNFILTERED) if kindle else (AMAZON_UNFILTERED, KINDLE)
    limit = raw_limit or RAW_CAPS[phase]
    heaps = {size: [] for size in SIZES}
    counts = {size: Counter() for size in SIZES}
    for identifier, rows in _groups(directory / source):
        size = len(rows)
        if size not in heaps:
            continue
        name = identifier.decode("ascii")
        if amazon_phase(name) != phase or not _eligible(rows):
            continue
        counts[size]["eligible_before_cap"] += 1
        candidate = _Candidate(identifier, reader_key(name), rows)
        heap = heaps[size]
        if len(heap) < limit:
            heapq.heappush(heap, candidate)
        elif (candidate.key, candidate.identifier) < (heap[0].key, heap[0].identifier):
            heapq.heapreplace(heap, candidate)

    selected = {candidate.identifier for heap in heaps.values() for candidate in heap}
    excluded = set()
    for filename, minimum in ((other, 1), ("Books.csv.gz", 49)):
        for identifier, rows in _groups(directory / filename):
            if identifier in selected and len(rows) >= minimum:
                excluded.add(identifier)
    del selected

    histories = {}
    for size, heap in heaps.items():
        counts[size]["selected_before_exclusions"] = len(heap)
        counts[size]["excluded_raw_cap"] = counts[size]["eligible_before_cap"] - len(heap)
        candidates = sorted(heap, key=lambda item: (item.key, item.identifier))
        survivors = [item for item in candidates if item.identifier not in excluded]
        counts[size]["excluded_other_or_filtered"] = len(candidates) - len(survivors)
        if phase == "development":
            counts[size]["excluded_development_cap"] = max(0, len(survivors) - DEVELOPMENT_KEEP)
            survivors = survivors[:DEVELOPMENT_KEEP]
        histories[size] = [
            (item.key + b"\0" + item.identifier,
             sorted(_events(item.rows), key=lambda event: (event[0], reader_key(event[1]))))
            for item in survivors
        ]
        # Discard the raw CSV rows before materializing the metadata catalog.
        heap.clear()
        del candidates, survivors
    del excluded
    wanted = {key for rows in histories.values() for _, events in rows for _, key, _ in events}
    catalog = _catalog(metadata, wanted)
    del wanted
    panels = {}
    for size, rows in histories.items():
        trials, selection = prepare(rows, catalog, minimum=size, targets=3 if size == 6 else 2, block_size=BLOCK)
        counts[size].update(selection)
        panels[size] = trials, dict(counts[size])
    needed = {key for trials, _ in panels.values() for trial in trials for _, key, _ in trial.history + trial.target}
    return panels, {key: catalog[key] for key in sorted(needed)}
