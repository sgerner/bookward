"""Offline readers for the Goodbooks-10k v1.0 CSV release, shared by training and evaluation."""

from __future__ import annotations

from collections import defaultdict
import csv
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
import re

from afterword_engine.isbn import canonical_isbn

# Never draw the popularity, rating or user identifiers from the title table.
# Selection by hash is independent of the votes and of the order of readers in the CSV.
FILE_DIGESTS = {
    "books.csv": "4d21d0e0433128657c752e3a3d0405ac0ec11675d6c70c64cb0abf4ab1acb76a",
    "ratings.csv": "1ee8a97172bd6d97147a30d9cfb3029ac240bd27ba2aa9365981c051c65113f8",
    "book_tags.csv": "8ff2f0659be9ddbe10bf47ba33b5b69024f893f017ac665236f15bc97d862950",
    "tags.csv": "87f316957564fa21c316a4f50afc87f07906f478f990eec027aaca00c536c449",
}


def verify_file(directory: Path, name: str) -> Path:
    path = directory / name
    digest = sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    if digest.hexdigest() != FILE_DIGESTS[name]:
        raise ValueError(f"Expected the Goodbooks-10k v1.0 copy of {name}")
    return path


def reader_key(identifier: str) -> bytes:
    return sha256(f"reader-ranking-v1:{identifier}".encode()).digest()


def partition(identifier: str) -> str:
    """Reserve disjoint readers at the start of each evaluation cohort."""
    bucket = reader_key(identifier)[0]
    if bucket < 16:
        return "development"
    if 51 <= bucket < 67:
        return "validation"
    if 102 <= bucket < 153:
        return "test"
    return "train"


def edition_isbn(short: str, long: str) -> str:
    """Use only a checked ISBN-10 corroborated by the release's ISBN-13.

    Some ISBN-10 values lost leading zeroes. The other column was often
    rounded to the nearest ten, so it cannot establish an ISBN on its own.
    """
    if not re.fullmatch(r"[0-9]{6,9}[0-9Xx]", short) or not short.strip("0"):
        return ""
    isbn = canonical_isbn(short.zfill(10))
    if not isbn or not long:
        return ""
    if long.isdigit():
        return isbn if isbn == long else ""
    if not re.fullmatch(r"9\.\d{1,11}[Ee]\+12", long):
        return ""
    return isbn if abs(Decimal(long) - int(isbn)) <= 5 else ""


def books(directory: Path):
    """Yield work and edition IDs, title, primary contributor and optional ISBN."""
    with verify_file(directory, "books.csv").open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            yield (
                int(row["book_id"]),
                row["goodreads_book_id"],
                " ".join(row["title"].split()),
                " ".join(row["authors"].split(",")[0].split()),
                edition_isbn(row["isbn"], row["isbn13"]),
            )


# Explicit topic whitelist. Discard personal shelves, reading status, star
# labels, counts, popularity, author names and user-written review text.
TOPICS = frozenset("""
adult-fiction adventure aliens animals apocalyptic art autobiography biography
biography-autobiography biography-memoir business chick-lit children childrens christian
christian-fiction classics comics coming-of-age contemporary contemporary-fiction
contemporary-romance cooking cozy-mystery crime crime-fiction detective detective-fiction drama
dystopia dystopian dystopian-fiction economics education epic-fantasy espionage essays
fairy-tale-retellings fairy-tales family fantasy fantasy-romance feminism fiction food friendship
ghost-stories gothic graphic-novels health high-fantasy historical historical-fantasy
historical-fiction historical-fiction-romance historical-mystery historical-non-fiction
historical-romance history horror humor humor-comedy humour inspirational lgbt lgbtq
literary-classics literary-fiction literature love magic magical-realism manga memoir
memoir-biography memoirs middle-grade military music mystery mystery-suspense mystery-thriller
mythology nature non-fiction non-fiction-books nonfiction paranormal paranormal-romance parenting
philosophy picture-book picture-books poetry poetry-plays politics post-apocalyptic psychology
queer realistic-fiction religion romance romantic-suspense sci-fi science science-fiction
science-fiction-fantasy self-help self-improvement short-stories short-story-collections sociology
space-opera spiritual spirituality sports spy steampunk supernatural survival suspense technology
thriller thriller-suspense time-travel travel true-crime urban-fantasy vampires war western
witches young-adult
""".split())

# Deduplicate aliases before applying the limit, so repeated spellings of
# one genre do not crowd out the others or receive additional weight.
_TOPIC_ALIASES = {
    "childrens": "children", "dystopian": "dystopia", "dystopian-fiction": "dystopia",
    "humour": "humor", "memoirs": "memoir", "non-fiction": "nonfiction",
    "non-fiction-books": "nonfiction", "picture-book": "picture books", "sci-fi": "science fiction",
}


def edition_topics(directory: Path) -> dict[str, list[str]]:
    with verify_file(directory, "tags.csv").open(encoding="utf-8", newline="") as handle:
        tags = {
            row["tag_id"]: _TOPIC_ALIASES.get(row["tag_name"], row["tag_name"].replace("-", " "))
            for row in csv.DictReader(handle) if row["tag_name"] in TOPICS
        }
    topics = defaultdict(list)
    with verify_file(directory, "book_tags.csv").open(encoding="utf-8", newline="") as handle:
        rows = csv.reader(handle)
        next(rows)
        for edition, tag, count in rows:
            label = tags.get(tag)
            if label and int(count) > 0 and len(topics[edition]) < 8 and label not in topics[edition]:
                topics[edition].append(label)
    return dict(topics)
