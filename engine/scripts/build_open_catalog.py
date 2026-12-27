"""Build an offline work index from one pinned Open Library release.

This program never opens a Bookward profile. Run it on a builder machine.
The engine uses only the small aggregate archive, without the raw dumps.
"""

from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass, field
from functools import lru_cache
import gzip
from hashlib import sha256
import json
from pathlib import Path
import re
import statistics
import sys

import numpy as np
from scipy.sparse import csr_matrix

ENGINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ENGINE))

from afterword_engine.identity import book_canonical_author_key, book_identity, canonical_part
from afterword_engine.isbn import canonical_isbn
from afterword_engine.open_catalog import catalog_key, topic_key

RELEASE = "2026-11-30"
SHA256 = {
    "authors": "d4e7c8f3ba09e10087e59880e707ec4671430ed27945580b246fd73fbcbbae89",
    "editions": "5566c9feec45126202c69005300d2c8604500fd7b1f7decc047b0a4861a6bee8",
    "lists": "d0bc4f5dc60fcb1e26be958e85b7677ea2037b2fb4b3574204563df6954686ad",
    "ratings": "0cf62372284d2d585dbb0aac25908e233f69fc33f1111d6bff46133f8d3283ef",
    "reading-log": "0989d0d1c7c330dfab13232478ec17dc180912d5163c8350d9135e1dbf0e4fa9",
    "redirects": "79759ab0d9a46f7ba560bbbb75ee020f93782618d44012748cf6c6fb6470a294",
    "works": "9f5a245c3eb7a07eceb9084b0e2f901ca4888da81beb49c814d5d5bf35e3ced6",
}
_WORK_FIELD = re.compile(rb'"works":\s*\[\s*\{\s*"key":\s*"/works/OL(\d+)W"')
_MAX_OWNER_WORKS = 150
_MAX_TOPICS = 6
_MIN_TOPIC_WORKS = 30
_MIN_PUBLISHER_WORKS = 12
_MAX_PUBLISHER_WORKS = 1500
_PLATFORM = re.compile(
    r"\b(?:independently published|createspace|kindle direct|lulu|authorhouse|"
    r"amazon|unknown|unidentified|self published|not identified|books on demand)\b"
)


def _verify(directory):
    for name, digest in SHA256.items():
        with (directory / f"{name}.txt.gz").open("rb") as handle:
            checksum = sha256()
            for block in iter(lambda: handle.read(1024 * 1024), b""):
                checksum.update(block)
        if checksum.hexdigest() != digest:
            raise ValueError(f"Expected Open Library {RELEASE} dump for {name}")


def _rows(directory, name):
    with gzip.open(directory / f"{name}.txt.gz", "rb") as source:
        for line in source:
            yield line.rstrip(b"\n").split(b"\t", 4)


def _id(value, *, author=False):
    if isinstance(value, dict):
        value = value.get("key")
    if isinstance(value, str):
        value = value.encode()
    prefix, suffix = (b"/authors/OL", b"A") if author else (b"/works/OL", b"W")
    if not isinstance(value, bytes) or not value.startswith(prefix) or not value.endswith(suffix):
        return 0
    digits = value[len(prefix):-1]
    if not 1 <= len(digits) <= 10 or not digits.isdigit():
        return 0
    number = int(digits)
    return number if 0 < number < 2**32 else 0


def _redirects(directory):
    works, authors = {}, {}
    for _, key, _, _, raw in _rows(directory, "redirects"):
        author = key.startswith(b"/authors/")
        origin = _id(key, author=author)
        if origin and (target := _id(json.loads(raw).get("location"), author=author)):
            (authors if author else works)[origin] = target
    for mapping in (works, authors):
        for origin, key in mapping.items():
            for _ in range(16):
                if key not in mapping:
                    break
                key = mapping[key]
            mapping[origin] = key if key not in mapping else 0
    return works, authors


def _shelves(rows, redirects):
    """One bounded, deduplicated set per creator, independent of list names."""
    # The archive interleaves owners. Grouping adjacent rows would count
    # repeated public lists by one person as independent votes.
    owners: dict[bytes, set[int]] = {}
    for _, list_path, _, _, raw in rows:
        owner, separator, _ = list_path.partition(b"/lists/")
        if not separator or not owner.startswith(b"/people/") or len(owner) <= len(b"/people/"):
            continue
        keys = owners.setdefault(owner, set())
        if len(keys) > _MAX_OWNER_WORKS:
            continue
        for seed in json.loads(raw).get("seeds") or []:
            key = _id(seed)
            key = redirects.get(key, key)
            if key:
                keys.add(key)
            if len(keys) > _MAX_OWNER_WORKS:
                break
    for keys in owners.values():
        if 2 <= len(keys) <= _MAX_OWNER_WORKS:
            yield sorted(keys)


def _select(directory, redirects):
    # Reading-log activity selects the catalog. It is not a like, an
    # endorsement, a unique-person count or a feature in the ranking.
    activity = Counter()
    for work, _, _, _ in _rows(directory, "reading-log"):
        key = _id(work)
        activity[redirects.get(key, key)] += 1
    chosen = {key for key, count in activity.items() if count >= 3}
    del activity
    votes = Counter()
    for work, _, rating, _ in _rows(directory, "ratings"):
        key = _id(work)
        key = redirects.get(key, key)
        if key and rating in {b"1", b"2", b"3", b"4", b"5"}:
            votes[key] += 1
    chosen.update(key for key, count in votes.items() if count >= 2)
    # Use ratings only to identify active catalog entries. Do not include
    # rating counts or averages in the artifact or use them for ranking.
    del votes
    shelves = list(_shelves(_rows(directory, "lists"), redirects))
    creators = Counter(key for shelf in shelves for key in shelf)
    chosen.update(key for key, count in creators.items() if count >= 3)
    chosen.discard(0)
    return chosen, shelves


@lru_cache(maxsize=200_000)
def _label(value):
    key = topic_key(value)
    return key if key and not any(word in key for word in (
        "new york times", "bestseller", "best seller", "reading list", "amazon", "award winner",
    )) else ""


def _subjects(raw):
    if not isinstance(raw, list):
        return ()
    return tuple(dict.fromkeys(
        k for v in raw[:50] if isinstance(v, str) and len(v) <= 100 and (k := _label(v))
    ))[:20]


@dataclass(slots=True)
class Work:
    title: str
    author_id: int
    topics: tuple[str, ...]
    key: int = 0
    editions: dict[str, tuple[int, str]] = field(default_factory=dict)


def _works(directory, chosen, authors):
    records = {}
    for _, key, _, _, raw in _rows(directory, "works"):
        work = _id(key)
        if work not in chosen:
            continue
        record = json.loads(raw)
        first = (record.get("authors") or [None])[0]
        if not isinstance(first, dict) or not (author := _id(first.get("author"), author=True)):
            continue
        author = authors.get(author, author)
        title = record.get("title")
        if author and isinstance(title, str) and 1 <= len(title) <= 512:
            records[work] = Work(title, author, _subjects(record.get("subjects")))
    return records


def _authors(directory, records):
    wanted = {rec.author_id for rec in records.values()}
    names = {}
    for _, key, _, _, raw in _rows(directory, "authors"):
        if (number := _id(key, author=True)) in wanted:
            name = json.loads(raw).get("name")
            if isinstance(name, str) and 1 <= len(name) <= 200:
                names[number] = name
    return names


def _unique(records, names):
    seen = Counter()
    for rec in records.values():
        identity = book_identity(rec.title, names.get(rec.author_id, ""))
        title, _, author = identity.partition("\x1f")
        if len(title) < 2 or len(author) < 3 or author in {
            "anonymous", "various", "various authors", "unknown", "unknown author", "multiple authors",
        }:
            continue
        rec.key = catalog_key(identity)
        seen[rec.key] += 1
    return {k: rec for k, rec in records.items() if rec.key and seen[rec.key] == 1}


def _ambiguous(directory, records, names, work_redirects, author_redirects):
    """Check canonical identities against works outside the activity sample.

    Keep names only for authors whose normalized name could collide, including
    distinct author records for the same name. A redirected work is one work.
    """
    wanted = {book_canonical_author_key(names[r.author_id]) for r in records.values()}
    possible = {}
    for _, key, _, _, raw in _rows(directory, "authors"):
        number = _id(key, author=True)
        name = json.loads(raw).get("name")
        if number and isinstance(name, str) and 1 <= len(name) <= 200:
            if book_canonical_author_key(name) in wanted:
                possible[number] = name
    selected = {rec.key for rec in records.values()}
    conflicts = set()
    for _, key, _, _, raw in _rows(directory, "works"):
        work = _id(key)
        if work_redirects.get(work, work) in records:
            continue
        item = json.loads(raw)
        first = (item.get("authors") or [None])[0]
        if not isinstance(first, dict):
            continue
        author = _id(first.get("author"), author=True)
        name = possible.get(author_redirects.get(author, author))
        title = item.get("title")
        if name and isinstance(title, str) and 1 <= len(title) <= 512:
            token = catalog_key(book_identity(title, name))
            if token in selected:
                conflicts.add(token)
    return conflicts


def _publisher(raw):
    if not isinstance(raw, list) or len(raw) != 1 or not isinstance(raw[0], str):
        return ""
    name = canonical_part(raw[0])
    return name if 3 <= len(name) <= 100 and not _PLATFORM.search(name) else ""


def _edition(rec, item, author, redirects):
    edition_authors = item.get("authors")
    if edition_authors:
        edition_author = _id(edition_authors[0], author=True)
        if redirects.get(edition_author, edition_author) != rec.author_id:
            return
    title = item.get("title")
    if not isinstance(title, str) or (
        title != rec.title and catalog_key(book_identity(title, author)) != rec.key
    ):
        return
    ids = item.get("isbn_13") or item.get("isbn_10")
    if not isinstance(ids, list):
        return
    identifiers = {v for raw in ids if (v := canonical_isbn(raw)).startswith(("978", "979"))}
    if len(identifiers) != 1:
        return
    isbn = identifiers.pop()
    pages = item.get("number_of_pages")
    if type(pages) is not int or not 16 <= pages <= 3000:
        pages = 0
    publisher = _publisher(item.get("publishers"))
    if not rec.topics:
        rec.topics = _subjects(item.get("subjects"))
    if pages or publisher:
        evidence = (pages, publisher)
        # Repeated catalog records for an edition are one observation. An
        # inconsistent identifier does not cast a vote for either edition.
        if rec.editions.setdefault(isbn, evidence) != evidence:
            rec.editions[isbn] = (0, "")


def _editions(directory, records, names, authors):
    with gzip.open(directory / "editions.txt.gz", "rb") as source:
        for line in source:
            match = _WORK_FIELD.search(line)
            if not match or (key := int(match.group(1))) not in records:
                continue
            item = json.loads(line.split(b"\t", 4)[4])
            works = item.get("works") or []
            if len(works) == 1 and key == _id(works[0]):
                rec = records[key]
                _edition(rec, item, names[rec.author_id], authors)


def _traits(work, shared):
    editions = [value for isbn, value in work.editions.items() if isbn not in shared]
    pages = [p for p, _ in editions if p]
    length = 0
    if len(pages) >= 2:
        middle = statistics.median(pages)
        if sum(abs(p - middle) <= 0.25 * middle for p in pages) >= 0.75 * len(pages):
            length = 1 + sum(middle >= n for n in (150, 300, 450, 650))
    publishers = [p for _, p in editions if p]
    imprint = ""
    if publishers:
        name, count = Counter(publishers).most_common(1)[0]
        if count > len(publishers) / 2:
            imprint = name
    return length, imprint


def _links(shelves, index):
    """Require at least three different creators before retaining a link."""
    row, col = [], []
    for i, shelf in enumerate(shelves):
        for work in set(shelf):
            if work in index:
                row.append(i)
                col.append(index[work])
    incidence = csr_matrix(
        (np.ones(len(row), dtype=np.int32), (row, col)), shape=(len(shelves), len(index))
    )
    counts = np.bincount(col, minlength=len(index))
    totals = incidence.T.tocsr()
    edges = []
    for start in range(0, len(index), 4096):
        co = (totals[start:start + 4096] @ incidence).tocoo()
        src, dest = co.row + start, co.col
        keep = (src < dest) & (co.data >= 3)
        for a, b, n in zip(src[keep], dest[keep], co.data[keep], strict=True):
            strength = n / np.sqrt((counts[a] + 10) * (counts[b] + 10))
            edges.append((int(a), int(b), max(1, round(float(strength) * 255))))
    return np.array(sorted(edges), dtype="<u4").reshape(-1, 3)


def _codebook(counts, minimum, maximum):
    # Store small integer codes. No publisher, subject or list text is needed
    # by the engine. Consecutive codes are versioned with the archive.
    labels = sorted(k for k, n in counts.items() if k and minimum <= n <= maximum)
    if len(labels) >= 2**16:
        raise ValueError("Catalog codebook exceeds 16 bits")
    return {k: i for i, k in enumerate(labels, 1)}


def _pack(records, shelves, conflicts=frozenset()):
    identifiers = Counter(isbn for work in records.values() for isbn in work.editions)
    shared = {isbn for isbn, n in identifiers.items() if n > 1}
    del identifiers
    attributes = {k: _traits(work, shared) for k, work in records.items()}
    topic_counts = Counter(t for rec in records.values() for t in rec.topics)
    topics = _codebook(topic_counts, _MIN_TOPIC_WORKS, 50_000)
    publishers = _codebook(Counter(v[1] for v in attributes.values()), _MIN_PUBLISHER_WORKS, _MAX_PUBLISHER_WORKS)
    entries = []
    for key, rec in records.items():
        subject_codes = [topics[t] for t in rec.topics if t in topics][:_MAX_TOPICS]
        length, publisher = attributes[key]
        imprint = publishers.get(publisher, 0)
        if subject_codes or length or imprint:
            entries.append((rec.key, key, subject_codes, length, imprint))
    entries.sort()
    if not entries:
        raise ValueError("No usable catalog records")
    index = {row[1]: i for i, row in enumerate(entries)}
    links = _links(shelves, index)
    labels = np.zeros((len(entries), _MAX_TOPICS), dtype="<u2")
    for i, row in enumerate(entries):
        labels[i, :len(row[2])] = row[2]
    # Columns of low-cardinality codes compress better when stored separately.
    return {
        "keys": np.array([e[0] for e in entries], dtype="<u8"),
        "works": np.array([e[1] for e in entries], dtype="<u4"),
        "requires_id": np.array([e[0] in conflicts for e in entries], dtype=np.uint8),
        "labels": labels.T.copy(),
        "topic_keys": np.array([catalog_key(k) for k in topics], dtype="<u8"),
        "lengths": np.array([e[3] for e in entries], dtype=np.uint8),
        "publishers": np.array([e[4] for e in entries], dtype="<u2"),
        "links": links,
    }


def build(directory, target):
    _verify(directory)
    work_redirects, author_redirects = _redirects(directory)
    chosen, shelves = _select(directory, work_redirects)
    records = _works(directory, chosen, author_redirects)
    names = _authors(directory, records)
    records = _unique(records, names)
    conflicts = _ambiguous(directory, records, names, work_redirects, author_redirects)
    print(f"{len(conflicts):,} selected identities also occur outside the activity sample")
    _editions(directory, records, names, author_redirects)
    arrays = _pack(records, shelves, conflicts)
    with target.open("xb") as handle:
        np.savez_compressed(handle, **arrays)
    print(f"{len(arrays['keys']):,} works, {len(arrays['links']):,} pairs, {target.stat().st_size:,} bytes")
    print(f"SHA-256 {sha256(target.read_bytes()).hexdigest()}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("target", type=Path)
    args = parser.parse_args()
    build(args.directory, args.target)
