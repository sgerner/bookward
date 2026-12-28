"""Disjoint, time-split public review samples for a short rating history."""

from __future__ import annotations

from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path
import re

from afterword_engine.identity import (
    BookRowIdentityMatcher,
    book_canonical_author_key,
    folded_catalog_title_identity_key,
)
from evaluate_reader_ranking import DAY_MS, amazon_phase
from evaluate_topic_transfer import _events
from goodbooks_data import reader_key
from reader_model_data import (
    AMAZON_UNFILTERED, KINDLE, PHASES, Trial, _catalog, _groups, _review_metadata,
)

BLOCK = 60
TARGETS = 2
PANELS = ("both", "single")
SINGLE_LIMITS = {"development": 24_000, "validation": 24_000, "test": 48_000}

_FORMAT = re.compile(r"\b(?:kindle(?:\s+unlimited)?|paperback|hardcover|hardback|e-?books?)\b", re.I)
_SUFFIX = re.compile(
    r"\s*[(\[]\s*(?:kindle(?:\s+edition)?|paperback|hardcover|hardback|e-?book(?:\s+edition)?)\s*[)\]]\s*$",
    re.I,
)
_MARKETING = re.compile(r":\s*(?:a novel|a memoir|a short story|an autobiography)\s*$", re.I)


def _panel(print_reviews: int, kindle_reviews: int) -> str | None:
    smaller, larger = sorted((print_reviews, kindle_reviews))
    if 2 <= smaller <= larger <= 4:
        return "both"
    if smaller == 1 and larger in (3, 4):
        return "single"
    return None


def _select(directory, phase, counts):
    # Store counts only for potentially usable Kindle accounts. Fetch their
    # events in a second scan after the much narrower intersection is known.
    kindle = {uid: len(rows) for uid, rows in _groups(directory / KINDLE) if 1 <= len(rows) <= 4}
    panels = {k: [] for k in PANELS}
    for uid, rows in _groups(directory / AMAZON_UNFILTERED):
        group = _panel(len(rows), kindle.get(uid, 0))
        if group is None or amazon_phase(uid.decode("ascii")) != phase:
            continue
        panels[group].append((reader_key(uid.decode("ascii")), uid, rows, kindle[uid]))
    del kindle
    for name, panel in panels.items():
        counts[name + "_raw"] = len(panel)
    panels["single"] = sorted(panels["single"])[:SINGLE_LIMITS[phase]]
    wanted = {uid: (name, digest, rows, size)
              for name in PANELS for digest, uid, rows, size in panels[name]}
    if len(wanted) != sum(len(p) for p in panels.values()):
        raise ValueError("Noncontiguous Books account")
    del panels
    if any(uid in wanted for uid, _ in _groups(directory / "Books.csv.gz")):
        raise ValueError("Unexpected filtered Books account")
    selected = []
    for uid, rows in _groups(directory / KINDLE):
        if uid not in wanted:
            continue
        name, digest, books, size = wanted.pop(uid)
        if len(rows) != size:
            raise ValueError("Unexpected Kindle account size")
        events = [
            (time, f"{source}:{work}", stars)
            for source, records in enumerate((books, rows))
            for time, work, stars in _events(records)
        ]
        selected.append((name, digest, events))
    if wanted:
        raise ValueError("Lost selected account")
    return selected


def _clean(work):
    """Retain the edition ID for duplicate checks only."""
    return {
        **work,
        "title": _SUFFIX.sub("", work["title"]).strip(),
        "genres": [g for g in work["genres"] if g.lower() != "books" and not _FORMAT.search(g)],
        "description": _FORMAT.sub("", work["description"]).strip(),
    }


def _alias(work):
    # Supplement the serving matcher for variant credits. Keep subtitles
    # and explicit volume numbers, even when a series name comes first.
    title = folded_catalog_title_identity_key(_MARKETING.sub("", work["title"]))
    names = book_canonical_author_key(work["author"]).split()
    while names and names[-1] in {"jr", "sr", "ii", "iii", "iv"}:
        names.pop()
    return (title, names[-1]) if title and names else None


class _Index:
    def __init__(self):
        self.matcher = BookRowIdentityMatcher()
        self.aliases = set()
        self.products = set()

    def add(self, key, work):
        self.matcher.add(work)
        self.products.add(key[2:])
        if alias := _alias(work):
            self.aliases.add(alias)

    def has(self, key, work):
        return key[2:] in self.products or _alias(work) in self.aliases or self.matcher.matches(work)


def _split(events, catalog, counts, prefix):
    missing = {key[0] for _, key, _ in events if key not in catalog}
    if missing:
        counts[prefix + "_missing"] += 1
        for source in missing:
            counts[prefix + "_missing_" + source] += 1
        return None
    ordered = sorted(events, key=lambda e: (e[0], reader_key(e[1])))
    if ordered[-TARGETS-1][0] // DAY_MS >= ordered[-TARGETS][0] // DAY_MS:
        counts[prefix + "_same_day"] += 1
        return None
    seen = _Index()
    for _, key, _ in ordered:
        if seen.has(key, catalog[key]):
            counts[prefix + "_repeat_" + key[0]] += 1
            return None
        seen.add(key, catalog[key])
    return ordered[:-TARGETS], ordered[-TARGETS:]


def prepare(selected, catalog, counts):
    readers = defaultdict(list)
    for group, digest, events in selected:
        h = len(events) - TARGETS
        prefix = f"{group}_{h}"
        counts[prefix + "_selected"] += 1
        result = _split(events, catalog, counts, prefix)
        if result is None:
            continue
        history, targets = result
        kindle = sum(key.startswith("1:") for _, key, _ in targets)
        # Equalize the target format mix for every reader sharing a pool.
        readers[group, h, kindle].append((targets[0][0], digest, history, targets))

    panels = {k: [] for k in PANELS}
    fingerprint = sha256()
    for (name, h, kindle), entries in sorted(readers.items()):
        prefix = f"{name}_{h}_{kindle}"
        pending = []
        prior, used = _Index(), _Index()
        for _, digest, history, targets in sorted(entries):
            if (any(used.has(k, catalog[k]) for _, k, _ in history + targets)
                    or any(prior.has(k, catalog[k]) for _, k, _ in targets)):
                counts[prefix + "_collision"] += 1
                continue
            for _, key, _ in history:
                prior.add(key, catalog[key])
            for _, key, _ in targets:
                used.add(key, catalog[key])
            pending.append((digest, history, targets))
            if len(pending) < BLOCK:
                continue
            pool = sorted((k for _, _, target in pending for _, k, _ in target), key=reader_key)
            fingerprint.update(repr((name, pool, pending)).encode("ascii"))
            panels[name].extend(Trial(history, target, pool) for _, history, target in pending)
            counts[prefix + "_blocks"] += 1
            pending = []
            prior, used = _Index(), _Index()
        counts[prefix + "_incomplete"] = len(pending)
    return panels, fingerprint.hexdigest()


def sample(directory: Path, phase: str):
    if phase not in PHASES:
        raise ValueError("Unexpected partition")
    releases = [_review_metadata(directory, source) for source in (False, True)]
    counts = Counter()
    selected = _select(directory, phase, counts)
    catalog = {}
    for source, path in enumerate(releases):
        wanted = {k[2:] for _, _, events in selected for _, k, _ in events if k[0] == str(source)}
        for key, item in _catalog(path, wanted).items():
            work = _clean(item)
            if work["title"]:
                catalog[f"{source}:{key}"] = work
    panels, digest = prepare(selected, catalog, counts)
    needed = {k for trials in panels.values() for t in trials for _, k, _ in t.history + t.target}
    for work in catalog.values():
        work.pop("isbn13", None)
    return panels, {k: catalog[k] for k in sorted(needed)}, dict(counts), digest
