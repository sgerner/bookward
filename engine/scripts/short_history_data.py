"""Shared inventories for a local exact-word comparison with few prior ratings."""
from __future__ import annotations

from collections import Counter
import heapq
from pathlib import Path

from evaluate_reader_ranking import DAY_MS, _distinct_works, amazon_phase, bookcrossing_by_size
from goodbooks_data import reader_key
from reader_model_data import (
    AMAZON_UNFILTERED, KINDLE, PHASES, _catalog, _groups, _review_metadata,
)
from semantic_reader_data import POPULATIONS, eligible, prepare

BLOCK = 16
TARGETS = 3


def _accounts(directory, population, phase, counts, *, extension):
    """Remove earlier-study and cross-category accounts before looking up books."""
    source, other = AMAZON_UNFILTERED, KINDLE
    if population == "kindle":
        source, other = other, source
    sizes = range(10, 18) if extension else range(7, 10)
    selected = {}
    for identifier, rows in _groups(directory / source):
        if len(rows) not in sizes or amazon_phase(identifier.decode("ascii")) != phase:
            continue
        events = eligible(rows, minimum=7)
        if events is not None:
            selected[identifier] = events
    counts["eligible_before_cross_exclusions"] = len(selected)
    for name, minimum in (("Books.csv.gz", 49), (other, 5)):
        for identifier, rows in _groups(directory / name):
            if len(rows) >= minimum:
                selected.pop(identifier, None)
    counts["eligible_raw_readers"] = len(selected)
    for identifier, events in selected.items():
        yield reader_key(identifier.decode("ascii")), events


def _extension_eligible(history, catalog, *, reused=False):
    """Separate the four-target boundary rejects from potential prior participants."""
    works = _distinct_works(history, catalog)
    return (
        10 <= len(works) <= 12
        and (works[-5][0] // DAY_MS < works[-4][0] // DAY_MS) == reused
    )


def load(directory: Path, population: str, phase: str, *, extension=False, reused=False, raw_limit=0):
    """Cap raw accounts in development only. Keep potential repeat readers separate."""
    if phase not in PHASES or raw_limit < 0 or (raw_limit and phase != "development"):
        raise ValueError("Invalid partition or raw limit")
    counts: Counter[str] = Counter()
    timed = population != "crossing"
    if reused and (not extension or not timed):
        raise ValueError("Only the Amazon extension has a prior-reader comparison")
    if not timed:
        if raw_limit:
            raise ValueError("Use the full Book-Crossing comparison")
        bounds = (10, 17) if extension else (7, 9)
        selected, catalog = bookcrossing_by_size(directory, phase, *bounds)
        # The loader independently shuffles each reader's explicit votes.
        # Preserve reader order and take the first twelve distinct works at most.
        histories = [
            (index.to_bytes(8, "big"), _distinct_works(events, catalog, first=12))
            for index, events in enumerate(selected)
        ]
    else:
        if population not in POPULATIONS:
            raise ValueError("Unknown population")
        path = _review_metadata(directory, population == "kindle")
        raw = _accounts(directory, population, phase, counts, extension=extension)
        histories = heapq.nsmallest(raw_limit, raw) if raw_limit else sorted(raw)
        counts["excluded_raw_limit"] = counts["eligible_raw_readers"] - len(histories)
        catalog = _catalog(path, {key for _, events in histories for _, key, _ in events})
        if extension:
            histories = [(k, h) for k, h in histories if _extension_eligible(h, catalog, reused=reused)]
    counts["catalog_records"] = len(catalog)
    trials, selection = prepare(
        histories, catalog, minimum=10 if extension else 7, targets=TARGETS, block_size=BLOCK, timed=timed,
    )
    counts.update(selection)
    needed = {k for t in trials for _, k, _ in t.history + t.target}
    return trials, {k: catalog[k] for k in sorted(needed)}, dict(counts)
