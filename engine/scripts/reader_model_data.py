"""Reader-disjoint inputs to the second ranking study. Offline public files only."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime
import gzip
from itertools import groupby, islice
import json
from pathlib import Path
import random
import re
from typing import Any

from evaluate_reader_ranking import (
    AMAZON_DIGESTS,
    AMAZON_UNFILTERED,
    AMAZON_UNFILTERED_SHA256,
    InsufficientPool,
    _distinct_works,
    _mixed_pool,
    _rows,
    _verify_release,
    amazon_phase,
    audit_cases,
    bookcrossing,
    cases,
    goodbooks,
    normalize_subjects,
)
from goodbooks_data import reader_key
from afterword_engine.isbn import canonical_isbn

START = int(datetime(2019, 1, 1, tzinfo=UTC).timestamp() * 1000)
CUTOFF = int(datetime(2020, 1, 1, tzinfo=UTC).timestamp() * 1000)
KINDLE = "0core/Kindle_Store.csv.gz"
KINDLE_METADATA = "meta_Kindle_Store.jsonl.gz"
REVIEW_DIGESTS = {
    "Books.csv.gz": AMAZON_DIGESTS["Books.csv.gz"],
    AMAZON_UNFILTERED: AMAZON_UNFILTERED_SHA256,
    KINDLE: "ff546c451edfb403d10099912b816b11600e689a599621167d4847331fdc0a0d",
    KINDLE_METADATA: "743be77d95e16cc341e9b3a005325a89ec327e93ff86255b32232967d7f8a9ca",
}
PHASES = ("development", "validation", "test")
LIGHT_BLOCK = 80
Event = tuple[int | None, str, float]
Catalog = dict[str, dict[str, Any]]


@dataclass
class Trial:
    history: list[Event]
    target: list[Event]
    pool: list[str]
    extra_judgments: list[Event] | None = None

    def rows(self, catalog: Catalog, *, subjects: bool = True):
        rated, candidates = _rows(self.history, [(None, k, None) for k in self.pool], catalog, subjects)
        for row, key in zip(rated, (e[1] for e in self.history), strict=True):
            if isbn := catalog[key].get("isbn13"):
                row["isbn13"] = isbn
        for row, key in zip(candidates, self.pool, strict=True):
            if isbn := catalog[key].get("isbn13"):
                row["isbn13"] = isbn
        return rated, candidates


def _add_judgments(trial: Trial, events: list[Event]) -> None:
    """Join already-distinct later events to an already-built pool by exact key."""
    target_keys = {key for _, key, _ in trial.target}
    unjudged = set(trial.pool) - target_keys
    trial.extra_judgments = [event for event in events if event[1] in unjudged]


def goodbooks_trials(directory: Path, phase: str, *, history: int = 25, limit: int = 0,
                     extended_judgments: bool = False):
    """Keep the v5 edition and population conventions when excluding past users."""
    if phase not in PHASES or history < 1 or limit < 0:
        raise ValueError("Invalid Goodbooks selection")
    if extended_judgments and history != 25:
        raise ValueError("Extended Goodbooks judgments require 25 prior ratings")
    histories, catalog = goodbooks(directory, phase)
    if phase == "test":
        if history != 25:
            raise ValueError("The fresh Goodbooks test uses 25 prior ratings")
        samples = list(islice(audit_cases(histories, catalog, len(histories), None, 3000), 3200, None))
    else:
        samples = list(cases(histories, catalog, history, len(histories)))
    trials = _mixed_trials(samples, catalog, limit)
    if extended_judgments:
        # The window retains the original event objects, including its first
        # identifiable work. Match those objects back to their source history.
        sources = {
            id(first): events for events in histories
            if (first := next((event for event in events if event[1] in catalog), None)) is not None
        }
        for trial in trials:
            events = _distinct_works(sources[id(trial.history[0])], catalog)
            _add_judgments(trial, events[len(trial.history) + len(trial.target):])
    return trials, catalog


def bookcrossing_trials(directory: Path, *, limit: int = 0):
    """Repeat the v5 external check. These are prior test readers, without dates."""
    if limit < 0:
        raise ValueError("Invalid Book-Crossing selection")
    histories, catalog = bookcrossing(directory, "test")
    samples = list(cases(histories, catalog, 25, len(histories)))
    return _mixed_trials(samples, catalog, limit), catalog


def _mixed_trials(samples, catalog, limit):
    # Keep exactly the v5 identities. Adding the ISBN column after sampling
    # would give the scorer a different set of duplicate keys.
    rng = random.Random(2612)
    population = [key for _, target in samples for _, key, _ in target]
    return [
        Trial(rated, target, _mixed_pool(rated, target, catalog, population, rng))
        for rated, target in samples[:limit or None]
    ]


def _groups(path: Path):
    # The pinned, rating-only releases have four unquoted ASCII fields per
    # record and consecutive rows for each user. Decode only selected events.
    with gzip.open(path, "rb") as records:
        if next(records).strip() != b"user_id,parent_asin,rating,timestamp":
            raise ValueError("Unexpected review header")
        for identifier, group in groupby(records, lambda row: row.partition(b",")[0]):
            yield identifier, list(group)


def _exclude(directory: Path, *, kindle: bool, light: bool = False) -> set[bytes]:
    previous = set()
    for filename in ("Books.csv.gz", AMAZON_UNFILTERED, KINDLE):
        # Anyone with enough Kindle events to enter the new study goes to
        # Kindle only, even if some reviews lack useful catalog data.
        minimum = 18 if light else 49
        if filename == KINDLE and not kindle:
            minimum = 6 if light else 18
        previous.update(key for key, group in _groups(directory / filename) if len(group) >= minimum)
    return previous


def _eligible_reviews(path: Path, excluded: set[bytes]):
    inventory: Counter[str] = Counter()
    histories = {}
    for identifier, rows in _groups(path):
        include = 18 <= len(rows) < 49 and identifier not in excluded
        events = []
        earlier = 0
        for row in rows:
            _, key, rating, stamp = row.split(b",")
            when = int(stamp)
            if START <= when < CUTOFF:
                inventory[key.decode("ascii")] += 1
            if include:
                events.append((when, key.decode("ascii"), int(float(rating))))
                earlier += when < CUTOFF
        if earlier >= 10 and len(events) - earlier >= 8:
            histories[identifier.decode("ascii")] = sorted(events)
    return inventory, histories


_PAGE_FIELDS = frozenset({
    "Print length", "Paperback", "Hardcover", "Mass Market Paperback", "Board book",
    "Library Binding", "Spiral bound", "Perfect Paperback", "Flexibound",
    "School & Library Binding", "Kindle Edition", "Trade Paperback",
})
_PAGE_COUNT = re.compile(r"([1-9][0-9]{0,4}) pages?")


def _listed_pages(details: dict[str, Any]) -> int | None:
    """Opt-in offline field. Multiple edition counts must agree exactly."""
    sizes = {
        int(match[1]) for key, value in details.items()
        if key in _PAGE_FIELDS and isinstance(value, str) and (match := _PAGE_COUNT.fullmatch(value.strip()))
    }
    if len(sizes) != 1:
        return None
    pages = sizes.pop()
    return pages if pages <= 10000 else None


def _catalog(path: Path, wanted: set[str], *, with_page_counts: bool = False) -> Catalog:
    catalog = {}
    with gzip.open(path, "rb") as source:
        for line in source:
            item = json.loads(line)
            key = item.get("parent_asin")
            if key not in wanted:
                continue
            author = item.get("author") or {}
            name = author.get("name") if isinstance(author, dict) else None
            title = (item.get("title") or "").strip()
            if not name or not title:
                continue
            details = item.get("details") or {}
            isbn = canonical_isbn(details.get("ISBN 13")) or canonical_isbn(details.get("ISBN 10"))
            catalog[key] = {
                "title": title[:512], "author": str(name)[:160],
                "genres": normalize_subjects([x for x in item.get("categories") or [] if x != "Books"]),
                "description": " ".join(str(s) for s in item.get("description") or [])[:600],
                "isbn13": isbn,
            }
            if with_page_counts:
                catalog[key]["page_count"] = _listed_pages(details)
    return catalog


def _split_reviews(inventory, histories, catalog, *, phases=PHASES, limit: int = 0,
                   extended_judgments: bool = False):
    population = [k for k in inventory.elements() if k in catalog]
    rng = {phase: random.Random(2612) for phase in phases}
    trials: dict[str, list[Trial]] = {phase: [] for phase in phases}
    for identifier in sorted(histories, key=reader_key):
        phase = amazon_phase(identifier)
        if phase not in trials or (limit and len(trials[phase]) >= limit):
            continue
        distinct = _distinct_works(histories[identifier], catalog)
        early = [e for e in distinct if e[0] < CUTOFF]
        target = [e for e in distinct if e[0] >= CUTOFF and e[1] in inventory][:8]
        if len(early) < 10 or len(target) < 8:
            continue
        target.sort(key=lambda e: reader_key(e[1]))
        pool = _mixed_pool(early, target, catalog, population, rng[phase], extra=32)
        trial = Trial(early[-10:], target, pool)
        if extended_judgments:
            _add_judgments(trial, [e for e in distinct if e[0] >= CUTOFF])
        trials[phase].append(trial)
    return trials


def _review_metadata(directory: Path, kindle: bool) -> Path:
    metadata = KINDLE_METADATA if kindle else "meta_Books.jsonl.gz"
    _verify_release(directory, {
        "Books.csv.gz": AMAZON_DIGESTS["Books.csv.gz"],
        AMAZON_UNFILTERED: REVIEW_DIGESTS[AMAZON_UNFILTERED],
        KINDLE: REVIEW_DIGESTS[KINDLE],
        metadata: REVIEW_DIGESTS[metadata] if kindle else AMAZON_DIGESTS[metadata],
    })
    return directory / metadata


def review_trials(directory: Path, *, kindle: bool, phases=PHASES, limit: int = 0,
                  extended_judgments: bool = False):
    """Use the same cutoff and pre-cutoff inventory for every reader in a category."""
    if not phases or set(phases) - set(PHASES) or limit < 0:
        raise ValueError("Invalid review selection")
    metadata = _review_metadata(directory, kindle)
    excluded = _exclude(directory, kindle=kindle)
    inventory, histories = _eligible_reviews(directory / (KINDLE if kindle else AMAZON_UNFILTERED), excluded)
    del excluded
    wanted = set(inventory)
    wanted.update(key for events in histories.values() for t, key, _ in events if t < CUTOFF)
    catalog = _catalog(metadata, wanted)
    trials = _split_reviews(inventory, histories, catalog, phases=phases, limit=limit,
                            extended_judgments=extended_judgments)
    needed = {k for group in trials.values() for trial in group for k in trial.pool}
    needed.update(k for group in trials.values() for trial in group for _, k, _ in trial.history)
    return trials, {k: catalog[k] for k in sorted(needed)}


def _contemporary_blocks(histories, catalog, limit, *, extended_judgments: bool = False):
    quarters = defaultdict(list)
    for identifier in sorted(histories, key=reader_key):
        events = _distinct_works(histories[identifier], catalog)
        early = [event for event in events if event[0] < CUTOFF]
        target = next((event for event in events if event[0] >= CUTOFF), None)
        if len(early) < 5 or target is None:
            continue
        date = datetime.fromtimestamp(target[0] / 1000, UTC)
        quarters[date.year, (date.month - 1) // 3].append(
            (early, [target], events if extended_judgments else None)
        )
    blocks = [
        group[i:i + LIGHT_BLOCK] for _, group in sorted(quarters.items())
        for i in range(0, len(group) - LIGHT_BLOCK + 1, LIGHT_BLOCK)
    ]
    rng = random.Random(381)
    rng.shuffle(blocks)
    trials = []
    for block in blocks:
        population = [target[0][1] for _, target, _ in block]
        try:
            group = [
                Trial(early[-5:], target, _mixed_pool(early, target, catalog, population, rng, extra=39))
                for early, target, _ in block
            ]
        except InsufficientPool:
            # Do not split a block when it contains too few distinct books.
            continue
        if extended_judgments:
            for trial, (_, _, events) in zip(group, block, strict=True):
                _add_judgments(trial, [e for e in events if e[0] >= CUTOFF])
        trials.extend(group)
        if limit and len(trials) >= limit:
            break
    return trials


def light_trials(directory: Path, phase: str, *, kindle: bool, limit: int = 0,
                 extended_judgments: bool = False):
    """Test five-book histories against the contemporary choices of other light readers."""
    if phase not in PHASES or limit < 0 or limit % LIGHT_BLOCK:
        raise ValueError("Light reader samples require whole blocks of 80")
    metadata = _review_metadata(directory, kindle)
    excluded = _exclude(directory, kindle=kindle, light=True)
    histories = {}
    for reader, records in _groups(directory / (KINDLE if kindle else AMAZON_UNFILTERED)):
        if not 6 <= len(records) < 18 or reader in excluded:
            continue
        identifier = reader.decode("ascii")
        if amazon_phase(identifier) != phase:
            continue
        events = []
        for row in records:
            _, key, rating, stamp = row.split(b",")
            events.append((int(stamp), key.decode("ascii"), int(float(rating))))
        if 5 <= sum(t < CUTOFF for t, _, _ in events) < len(events):
            histories[identifier] = sorted(events)
    del excluded
    catalog = _catalog(metadata, {k for events in histories.values() for _, k, _ in events})
    trials = _contemporary_blocks(histories, catalog, limit, extended_judgments=extended_judgments)
    needed = {k for trial in trials for k in trial.pool}
    needed.update(k for trial in trials for _, k, _ in trial.history)
    return trials, {k: catalog[k] for k in sorted(needed)}
