"""Account-disjoint evaluation pools for Find similar on pinned public reviews."""
from __future__ import annotations

from collections import Counter
from hashlib import sha256
import heapq
from pathlib import Path

from evaluate_reader_ranking import DAY_MS, amazon_phase
from evaluate_topic_transfer import _events
from goodbooks_data import reader_key
from reader_model_data import AMAZON_UNFILTERED, KINDLE, PHASES, _catalog, _groups, _review_metadata
from semantic_reader_data import POPULATIONS, prepare

BLOCK = 120
RAW_CAPS = {"development": 22_000, "validation": 80_000, "test": 160_000}
SEMANTIC_CAPS = {"development": 4_000, "validation": 40_000, "test": 72_000}


def _eligible(source, phase, counts, *, semantic=False):
    for identifier, rows in _groups(source):
        if len(rows) != 2:
            continue
        name = identifier.decode("ascii")
        if amazon_phase(name) != phase:
            continue
        key = reader_key(name)
        if key[-1] % 2 != int(semantic):
            continue  # Odd final hash bytes are reserved for semantic retrieval.
        first, second = (int(r.rpartition(b",")[2]) // DAY_MS for r in rows)
        if first != second:
            counts["eligible"] += 1
            yield key, identifier, rows


def sample(directory: Path, population: str, phase: str, *, raw_limit: int = 0, semantic: bool = False):
    """Use both reviews as-is. Do not select on stars, topics or description coverage."""
    caps = SEMANTIC_CAPS if semantic else RAW_CAPS
    if (population not in POPULATIONS or phase not in PHASES or raw_limit < 0
            or (raw_limit and (phase != "development" or raw_limit > caps[phase]))):
        raise ValueError("Invalid population, partition, or raw limit")
    kindle = population == "kindle"
    metadata = _review_metadata(directory, kindle)
    source, other = (KINDLE, AMAZON_UNFILTERED) if kindle else (AMAZON_UNFILTERED, KINDLE)
    counts = Counter()
    raw = heapq.nsmallest(raw_limit or caps[phase], _eligible(directory / source, phase, counts, semantic=semantic))
    counts["before_exclusions"] = len(raw)
    selected = {identifier for _, identifier, _ in raw}
    if len(selected) != len(raw):
        raise ValueError("Noncontiguous account in a pinned input")
    for filename, label in ((other, "other_format"), ("Books.csv.gz", "filtered_books")):
        before = len(selected)
        for identifier, _ in _groups(directory / filename):
            selected.discard(identifier)
        counts["excluded_" + label] = before - len(selected)
    histories = [
        (key + b"\0" + identifier, sorted(_events(rows)))
        for key, identifier, rows in raw if identifier in selected
    ]
    del raw, selected
    catalog = _catalog(metadata, {work for _, events in histories for _, work, _ in events})
    trials, grouping = prepare(histories, catalog, minimum=2, targets=1, block_size=BLOCK)
    counts.update(grouping)
    del histories
    fingerprint = sha256()
    for trial in trials:
        fingerprint.update(repr((trial.history, trial.target)).encode("ascii"))
        fingerprint.update(b"\n")
    needed = {k for t in trials for _, k, _ in t.history + t.target}
    return trials, {k: catalog[k] for k in sorted(needed)}, dict(counts), fingerprint.hexdigest()
