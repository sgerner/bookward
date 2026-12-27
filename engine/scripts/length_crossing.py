"""Recover a Book-Crossing stress test's page counts without using its ratings."""
from __future__ import annotations

import csv
from hashlib import sha256
import json
from pathlib import Path

from afterword_engine.identity import book_catalog_title_identity_key
from afterword_engine.isbn import canonical_isbn
from build_open_catalog import SHA256, _id, _rows
from evaluate_reader_ranking import BOOKCROSSING_DIGESTS, _verify_release


def _candidate(item, wanted):
    if type(item.get("number_of_pages")) is not int or not 12 <= item["number_of_pages"] <= 2048:
        return None
    raw = []
    for field in ("isbn_13", "isbn_10"):
        values = item.get(field)
        if isinstance(values, list):
            raw.extend(s for s in values if isinstance(s, str))
    if not any(s.strip().upper() in wanted for s in raw):
        return None
    identifiers = {v for s in raw if (v := canonical_isbn(s))}
    if len(identifiers) != 1:
        return None
    identifier = identifiers.pop()
    works = item.get("works")
    if not isinstance(works, list) or len(works) != 1 or not (work := _id(works[0])):
        return None
    title = str(item.get("title") or "").strip()
    subtitle = str(item.get("subtitle") or "").strip()
    key = book_catalog_title_identity_key(f"{title}: {subtitle}" if subtitle else title)
    return identifier, (work, item["number_of_pages"], key)


def edition_lengths(crossing: Path, library: Path) -> dict[str, int]:
    """Accept one exact canonical ISBN, work, page count and catalog title."""
    _verify_release(crossing, {"Books.csv": BOOKCROSSING_DIGESTS["Books.csv"]})
    with (library / "editions.txt.gz").open("rb") as source:
        checksum = sha256()
        for block in iter(lambda: source.read(1024 * 1024), b""):
            checksum.update(block)
        if checksum.hexdigest() != SHA256["editions"]:
            raise ValueError("Open Library edition release mismatch")
    books = {}
    wanted = set()
    with (crossing / "Books.csv").open(encoding="utf-8", newline="") as source:
        for row in csv.DictReader(source):
            key = row["ISBN"]
            if value := canonical_isbn(key):
                books[key] = value, row["Book-Title"]
                wanted.update((key.strip().upper(), value))

    editions = {}
    for *_, payload in _rows(library, "editions"):
        if b'"number_of_pages"' not in payload or b'"isbn_' not in payload:
            continue
        result = _candidate(json.loads(payload), wanted)
        if result is not None:
            key, evidence = result
            if editions.setdefault(key, evidence) != evidence:
                editions[key] = None
    return {
        key: match[1] for key, (identifier, title) in books.items()
        if (match := editions.get(identifier)) and match[2] and match[2] == book_catalog_title_identity_key(title)
    }
