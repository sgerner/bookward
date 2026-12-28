"""Independent public page-length comparisons with reader-relative cutoffs.

Only the focal format supplies rated examples. The other format guards
against double counting a work or a reader in a different panel.
"""
from __future__ import annotations

from collections import Counter
from pathlib import Path

from afterword_engine.identity import BookRowIdentityMatcher
from evaluate_reader_ranking import DAY_MS, _distinct_works, amazon_phase
from evaluate_topic_transfer import _events
from goodbooks_data import reader_key
from reader_model_data import (
    AMAZON_UNFILTERED, CUTOFF, KINDLE, PHASES, START, Catalog, Event, Trial, _catalog,
    _groups, _review_metadata,
)

BLOCK = 8
TARGETS = 8
PANELS = ("books", "books-blocked", "kindle-blocked")


def panel(*, kindle: bool, total: int, other: int, earlier: int, later_listed: int) -> str | None:
    """Apply earlier studies' raw-count guards before any deduplication."""
    if not 18 <= total <= 48 or other >= (49 if kindle else 18):
        return None
    if other < 5 and total < 29:
        return None
    if earlier >= 10 and total - earlier >= 8:
        if later_listed >= 8:
            return None
        return "kindle-blocked" if kindle else "books-blocked"
    return "books" if not kindle and other >= 6 else None


def _select(path: Path, other_path: Path, excluded: set[bytes], phase: str, *, partition=None):
    """Read only identifiers and dates until eligibility has been settled."""
    partition = partition or amazon_phase
    kindle = path.name == Path(KINDLE).name
    possible = {}
    needed = set()
    for identifier, rows in _groups(path):
        if not 18 <= len(rows) <= 48 or identifier in excluded:
            continue
        if partition(identifier.decode("ascii")) != phase:
            continue
        later = [r.split(b",", 2)[1] for r in rows if int(r.rpartition(b",")[2]) >= CUTOFF]
        earlier = len(rows) - len(later)
        if kindle and (earlier < 10 or len(later) < 8):
            continue
        possible[identifier] = (rows, earlier, later)
        if earlier >= 10 and len(later) >= 8:
            needed.update(later)
    inventory = set()
    for _, rows in _groups(path):
        for row in rows:
            if START <= int(row.rpartition(b",")[2]) < CUTOFF:
                key = row.split(b",", 2)[1]
                if key in needed:
                    inventory.add(key)
    other = {i: rows for i, rows in _groups(other_path) if i in possible}
    for identifier, (rows, earlier, later) in possible.items():
        cross = other.get(identifier, [])
        selected = panel(
            kindle=kindle, total=len(rows), other=len(cross), earlier=earlier,
            later_listed=sum(k in inventory for k in later),
        )
        if selected:
            # No scores from the other format enter the study.
            prior = [(int(r.rpartition(b",")[2]), r.split(b",", 2)[1].decode("ascii")) for r in cross]
            history = sorted(_events(rows), key=lambda e: (e[0], reader_key(e[1])))
            yield selected, reader_key(identifier.decode("ascii")), history, prior


def prepare(
    records: list[tuple[bytes, list[Event], list[tuple[int, str]]]],
    catalog: Catalog,
    other: Catalog,
    *,
    minimum_history: int = 10,
    block_size: int = BLOCK,
    targets: int = TARGETS,
):
    """Take the last distinct works, with whole days out of history."""
    if minimum_history < 1 or block_size < 2 or targets < 1:
        raise ValueError("Invalid shared inventory dimensions")
    counts = Counter(raw_readers=len(records))
    selected = []
    for identifier, events, cross in records:
        distinct = _distinct_works(events, catalog)
        if len(distinct) < minimum_history + targets:
            counts["too_few_works"] += 1
            continue
        history, target = distinct[:-targets], distinct[-targets:]
        cutoff = target[0][0] // DAY_MS
        if history[-1][0] // DAY_MS >= cutoff:
            counts["same_day"] += 1
            continue
        # The other catalog can list another edition with a different
        # identifier. Use the same broad title/author and ISBN matcher as
        # the ranker. Drop the reader when another-format work through
        # that day cannot be resolved, even when its raw key differs.
        prior_keys = {k for t, k in cross if t // DAY_MS <= cutoff}
        cross_books = [other[k] for k in sorted(prior_keys) if k in other]
        counts["other_works_without_metadata"] += len(prior_keys) - len(cross_books)
        if len(cross_books) != len(prior_keys):
            counts["unresolved_other_history"] += 1
            continue
        prior = BookRowIdentityMatcher()
        for book in cross_books:
            prior.add(book)
        if any(k in prior_keys or prior.matches(catalog[k]) for _, k, _ in target):
            counts["known_in_other_format"] += 1
            continue
        selected.append((target[0][0], identifier, history, target, prior_keys, cross_books))

    # Sort by first target timestamp, then stable identifier. No rating or
    # page count can affect membership, order, or target ownership.
    selected.sort(key=lambda row: (row[0], row[1]))
    trials = []
    block = []
    prior = BookRowIdentityMatcher()
    future = BookRowIdentityMatcher()
    prior_keys = set()
    future_keys = set()
    for _, _, history, target, cross_keys, cross_books in selected:
        books = [catalog[k] for _, k, _ in history] + cross_books
        if (
            not future_keys.isdisjoint(cross_keys) or any(future.matches(book) for book in books)
            or any(k in prior_keys or prior.matches(catalog[k]) or future.matches(catalog[k]) for _, k, _ in target)
        ):
            counts["collision_with_peer"] += 1
            continue
        prior_keys.update(cross_keys)
        for book in books:
            prior.add(book)
        for _, key, _ in target:
            future_keys.add(key)
            future.add(catalog[key])
        block.append((history, target))
        if len(block) == block_size:
            pool = sorted(future_keys, key=reader_key)
            if len(pool) != block_size * targets:
                raise ValueError("Incomplete shared pool")
            trials.extend(Trial(h, t, pool) for h, t in block)
            block.clear()
            prior, future = BookRowIdentityMatcher(), BookRowIdentityMatcher()
            prior_keys.clear()
            future_keys.clear()
    counts["incomplete"] = len(block)
    counts["readers"] = len(trials)
    counts["blocks"] = len(trials) // block_size
    return trials, counts


def load(directory: Path, phase: str):
    if phase not in PHASES:
        raise ValueError("Invalid reader partition")
    paths = [_review_metadata(directory, kindle) for kindle in (False, True)]
    sources = [directory / name for name in (AMAZON_UNFILTERED, KINDLE)]
    excluded = {i for i, rows in _groups(directory / "Books.csv.gz") if len(rows) >= 49}
    records = {name: [] for name in PANELS}
    wanted = [set(), set()]
    seen = set()
    for index, path in enumerate(sources):
        for name, identifier, history, cross in _select(path, sources[1 - index], excluded, phase):
            if identifier in seen:
                raise ValueError("Reader appears more than once")
            seen.add(identifier)
            records[name].append((identifier, history, cross))
            wanted[index].update(k for _, k, _ in history)
            wanted[1 - index].update(k for _, k in cross)
    catalogs = [_catalog(path, keys, with_page_counts=True) for path, keys in zip(paths, wanted, strict=True)]
    result = {}
    for name in PANELS:
        index = int(name == "kindle-blocked")
        trials, counts = prepare(records[name], catalogs[index], catalogs[1 - index])
        keys = {k for t in trials for _, k, _ in (*t.history, *t.target)}
        result[name] = trials, {k: catalogs[index][k] for k in sorted(keys)}, counts
    return result
