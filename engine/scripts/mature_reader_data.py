"""Public review panels for estimating long-history score changes.

Use only development accounts and the untouched remainders of two
experiments stopped in validation. Partition accounts before forming
groups, even when multiple formats share a reader.
"""
from __future__ import annotations

from collections import Counter
from pathlib import Path

from evaluate_reader_ranking import DAY_MS, _distinct_works
from evaluate_topic_transfer import BOOKS_CUTOFF, _events
from goodbooks_data import reader_key
from length_study_data import PANELS as LIGHTER_PANELS, _select, prepare
from reader_model_data import (
    AMAZON_UNFILTERED, KINDLE, PHASES, Catalog, Event, _catalog, _groups, _review_metadata,
)

PRIMARY = "earlier"
LONG = (PRIMARY, "incomplete")
PANELS = LONG + LIGHTER_PANELS
MINIMUM = 25
RANGES = {"development": (0, 50), "validation": (102, 152), "test": (153, 255)}


def partition(identifier: str) -> str | None:
    bucket = reader_key(identifier)[0]
    return next((key for key, (lo, hi) in RANGES.items() if lo <= bucket <= hi), None)


def shape(panel: str) -> tuple[int, int]:
    """Readers per complete group and judged titles per reader."""
    if panel not in PANELS:
        raise ValueError("Unknown reader panel")
    return (10, 12) if panel in LONG else (8, 8)


def _long_eligibility(paths: list[Path], filtered: Path, phase: str):
    # Reserve every account with at least 49 filtered rows, regardless
    # of the number of distinct editions and the total in the other format.
    excluded, earlier = set(), set()
    for key, rows in _groups(filtered):
        if len(rows) < 49:
            continue
        excluded.add(key)
        if len(rows) < 274 and partition(key.decode("ascii")) == phase:
            if sum(t >= BOOKS_CUTOFF for t, _, _ in _events(rows)) < 24:
                earlier.add(key)
    raw = {}
    for key, rows in _groups(paths[0]):
        if not 49 <= len(rows) < 274 or (key in excluded and key not in earlier):
            continue
        if partition(key.decode("ascii")) != phase:
            continue
        # Use the full raw chronology on both panels. Reviews absent
        # from the filtered release might identify an earlier edition.
        events = _events(rows)
        recent = sum(t >= BOOKS_CUTOFF for t, _, _ in events)
        if (recent < 24) != (key in earlier):
            continue
        name = PRIMARY if key in earlier else "incomplete"
        raw[key] = (name, sorted(events, key=lambda e: (e[0], reader_key(e[1]))))
    other = {
        key: [(int(r.rpartition(b",")[2]), r.split(b",", 2)[1].decode("ascii")) for r in rows]
        for key, rows in _groups(paths[1]) if key in raw
    }
    result = [
        (name, reader_key(key.decode("ascii")), events, other.get(key, []))
        for key, (name, events) in raw.items()
    ]
    return excluded, result


def _eligible_long(events: list[Event], catalog: Catalog, name: str, counts: Counter):
    # Bound overlap by the raw product IDs, independent of dedup rules.
    if name == "incomplete" and len({k for _, k, _ in events if k in catalog}) >= 49:
        counts["possible_filtered_overlap"] += 1
        return []
    _, targets = shape(name)
    distinct = _distinct_works(events, catalog)
    if len(distinct) < MINIMUM + targets:
        counts["too_few_distinct"] += 1
        return []
    day = distinct[-targets][0] // DAY_MS
    history = [e for e in distinct[:-targets] if e[0] // DAY_MS < day]
    if len(history) < MINIMUM:
        counts["too_few_before_cutoff_day"] += 1
        return []
    counts["embargoed"] += len(distinct) - len(history) - targets
    return history + distinct[-targets:]


def load(directory: Path, phase: str):
    if phase not in PHASES:
        raise ValueError("Invalid study partition")
    metadata = [_review_metadata(directory, kindle) for kindle in (False, True)]
    sources = [directory / file for file in (AMAZON_UNFILTERED, KINDLE)]
    excluded, long_rows = _long_eligibility(sources, directory / "Books.csv.gz", phase)
    selected = {panel: [] for panel in PANELS}
    seen = set()
    needed = [set(), set()]

    def collect(rows, format_index):
        for name, identifier, history, cross in rows:
            if identifier in seen:
                raise ValueError("Repeated account across panels")
            seen.add(identifier)
            selected[name].append((identifier, history, cross))
            needed[format_index].update(k for _, k, _ in history)
            needed[1 - format_index].update(k for _, k in cross)

    collect(long_rows, 0)
    for i, path in enumerate(sources):
        collect(_select(path, sources[1-i], excluded, phase, partition=partition), i)
    catalogs = [_catalog(path, keys) for path, keys in zip(metadata, needed, strict=True)]
    result = {}
    for name in PANELS:
        size, targets = shape(name)
        i = int(name == "kindle-blocked")
        catalog, other = catalogs[i], catalogs[1-i]
        records = selected[name]
        extra = Counter(raw_eligible=len(records))
        if name in LONG:
            records = [
                (identifier, eligible, cross) for identifier, events, cross in records
                if (eligible := _eligible_long(events, catalog, name, extra))
            ]
        trials, counts = prepare(
            records, catalog, other, minimum_history=MINIMUM, block_size=size, targets=targets,
        )
        counts.update(extra)
        keys = {k for trial in trials for _, k, _ in (*trial.history, *trial.target)}
        result[name] = trials, {k: catalog[k] for k in sorted(keys)}, counts
    return result
