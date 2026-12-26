"""Reader-disjoint inputs to the second ranking study. Offline public files only."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime
import gzip
from itertools import groupby, islice
import json
from pathlib import Path
import random
from typing import Any

from evaluate_reader_ranking import (
    AMAZON_DIGESTS,
    AMAZON_UNFILTERED,
    AMAZON_UNFILTERED_SHA256,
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
Event = tuple[int | None, str, float]
Catalog = dict[str, dict[str, Any]]


@dataclass
class Trial:
    history: list[Event]
    target: list[Event]
    pool: list[str]

    def rows(self, catalog: Catalog, *, subjects: bool = True):
        rated, candidates = _rows(self.history, [(None, k, None) for k in self.pool], catalog, subjects)
        for row, key in zip(rated, (e[1] for e in self.history), strict=True):
            if isbn := catalog[key].get("isbn13"):
                row["isbn13"] = isbn
        for row, key in zip(candidates, self.pool, strict=True):
            if isbn := catalog[key].get("isbn13"):
                row["isbn13"] = isbn
        return rated, candidates


def goodbooks_trials(directory: Path, phase: str, *, history: int = 25, limit: int = 0):
    """Keep the v5 edition and population conventions when excluding past users."""
    if phase not in PHASES or history < 1 or limit < 0:
        raise ValueError("Invalid Goodbooks selection")
    histories, catalog = goodbooks(directory, phase)
    if phase == "test":
        if history != 25:
            raise ValueError("The fresh Goodbooks test uses 25 prior ratings")
        samples = list(islice(audit_cases(histories, catalog, len(histories), None, 3000), 3200, None))
    else:
        samples = list(cases(histories, catalog, history, len(histories)))
    return _mixed_trials(samples, catalog, limit), catalog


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


def _exclude(directory: Path, *, kindle: bool) -> set[bytes]:
    previous = set()
    for filename in ("Books.csv.gz", AMAZON_UNFILTERED, KINDLE):
        # Anyone with enough Kindle events to enter the new study goes to
        # Kindle only, even if some reviews lack useful catalog data.
        minimum = 18 if filename == KINDLE and not kindle else 49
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


def _catalog(path: Path, wanted: set[str]) -> Catalog:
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
    return catalog


def _split_reviews(inventory, histories, catalog, *, phases=PHASES, limit: int = 0):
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
        trials[phase].append(Trial(early[-10:], target, pool))
    return trials


def review_trials(directory: Path, *, kindle: bool, phases=PHASES, limit: int = 0):
    """Use the same cutoff and pre-cutoff inventory for every reader in a category."""
    if not phases or set(phases) - set(PHASES) or limit < 0:
        raise ValueError("Invalid review selection")
    metadata = KINDLE_METADATA if kindle else "meta_Books.jsonl.gz"
    _verify_release(directory, {
        "Books.csv.gz": AMAZON_DIGESTS["Books.csv.gz"],
        AMAZON_UNFILTERED: REVIEW_DIGESTS[AMAZON_UNFILTERED],
        KINDLE: REVIEW_DIGESTS[KINDLE],
        metadata: REVIEW_DIGESTS[metadata] if kindle else AMAZON_DIGESTS[metadata],
    })
    excluded = _exclude(directory, kindle=kindle)
    inventory, histories = _eligible_reviews(directory / (KINDLE if kindle else AMAZON_UNFILTERED), excluded)
    del excluded
    wanted = set(inventory)
    wanted.update(key for events in histories.values() for t, key, _ in events if t < CUTOFF)
    catalog = _catalog(directory / metadata, wanted)
    trials = _split_reviews(inventory, histories, catalog, phases=phases, limit=limit)
    needed = {k for group in trials.values() for trial in group for k in trial.pool}
    needed.update(k for group in trials.values() for trial in group for _, k, _ in trial.history)
    return trials, {k: catalog[k] for k in sorted(needed)}
