"""Disjoint public Books panels for established readers, with chronological judgments."""
from __future__ import annotations

from collections import Counter
from pathlib import Path

from evaluate_reader_ranking import DAY_MS, _distinct_works, amazon_phase
from evaluate_topic_transfer import BOOKS_CUTOFF, _events
from goodbooks_data import reader_key
from reader_model_data import (
    AMAZON_UNFILTERED, PHASES, Catalog, Event, _catalog, _groups, _review_metadata,
)
from semantic_reader_data import prepare


PANELS = ("earlier", "incomplete")
BLOCK = 10
TARGETS = 12
MINIMUM = 25


def eligible(records: list[bytes], panel: str) -> list[Event] | None:
    """Both panels still require a disjoint account and the catalog filters below."""
    if panel not in PANELS:
        raise ValueError("Unknown panel")
    if not 49 <= len(records) < 274:
        return None
    events = _events(records)
    recent = sum(t >= BOOKS_CUTOFF for t, _, _ in events)
    if (recent < 24) != (panel == "earlier"):
        return None
    return sorted(events, key=lambda row: (row[0], reader_key(row[1])))


def histories(directory: Path, phase: str):
    """Reserve entire reader IDs across the two releases before looking at any works."""
    if phase not in PHASES:
        raise ValueError("Unknown phase")
    reserved = set()
    earlier, incomplete = [], []
    for raw, records in _groups(directory / "Books.csv.gz"):
        if len(records) >= 49:
            reserved.add(raw)
            identifier = raw.decode("ascii")
            if amazon_phase(identifier) == phase and (events := eligible(records, "earlier")):
                earlier.append((reader_key(identifier), events))
    for raw, records in _groups(directory / AMAZON_UNFILTERED):
        if raw in reserved or len(records) < 49:
            continue
        identifier = raw.decode("ascii")
        if amazon_phase(identifier) == phase and (events := eligible(records, "incomplete")):
            incomplete.append((reader_key(identifier), events))
    return {"earlier": earlier, "incomplete": incomplete}


def prepare_panel(
    raw: list[tuple[bytes, list[Event]]], catalog: Catalog, panel: str, *, block_size: int = BLOCK,
):
    if panel not in PANELS:
        raise ValueError("Unknown panel")
    counts: Counter[str] = Counter(eligible_raw=len(raw))
    rows = []
    for identifier, events in raw:
        # The earlier v5 book loader required 49 distinct works with title
        # and author. Count even duplicate editions under different ASINs
        # here so no changes in the identity matcher can admit an old case.
        if panel == "incomplete" and len({k for _, k, _ in events if k in catalog}) >= 49:
            counts["excluded_possible_overlap"] += 1
            continue
        distinct = _distinct_works(events, catalog)
        if len(distinct) < MINIMUM + TARGETS:
            counts["excluded_few_works"] += 1
            continue
        target = distinct[-TARGETS:]
        cutoff = target[0][0] // DAY_MS
        history = [row for row in distinct[:-TARGETS] if row[0] // DAY_MS < cutoff]
        if len(history) < MINIMUM:
            counts["excluded_few_prior_days"] += 1
            continue
        counts["embargoed_works"] += len(distinct) - len(history) - TARGETS
        rows.append((identifier, history + target))
    trials, prepared = prepare(
        rows, catalog, minimum=MINIMUM + TARGETS, block_size=block_size, targets=TARGETS,
    )
    if prepared["excluded_insufficient_distinct"] or prepared["excluded_same_day_boundary"]:
        raise ValueError("History identity or strict day split changed during grouping")
    return trials, {**counts, **prepared}


def load(directory: Path, phase: str, *, block_size: int = BLOCK):
    """Load one phase at a time and keep reader keys out of the finished cases."""
    metadata = _review_metadata(directory, False)
    groups = histories(directory, phase)
    keys = {k for rows in groups.values() for _, events in rows for _, k, _ in events}
    catalog = _catalog(metadata, keys)
    cases = {}
    for panel, rows in groups.items():
        trials, counts = prepare_panel(rows, catalog, panel, block_size=block_size)
        required = {key for trial in trials for key in trial.pool}
        required.update(key for trial in trials for _, key, _ in trial.history)
        cases[panel] = trials, {k: catalog[k] for k in sorted(required)}, counts
    return cases
