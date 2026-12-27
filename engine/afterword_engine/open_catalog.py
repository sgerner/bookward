"""Fixed public catalog evidence for an identified work, including Seattle subject tags."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from functools import lru_cache
from hashlib import blake2b, sha256
import io
import logging
from pathlib import Path
from typing import Any

import numpy as np

from .config import settings
from .identity import _work_match_keys, book_identity, canonical_part
from .lexical import title_terms
from .subjects import NOISE_SUBJECTS

LOGGER = logging.getLogger(__name__)
CATALOG_SHA256 = "25596050190d23aca772225bae12c69a283145171f8374a58734cdf10b1c6457"
SUBJECTS_SHA256 = "cc133776f0a7fec1792daf150539ae61e0a39457130044c6aea032061500130f"
_CATALOG_PATH = Path(__file__).with_name("reference") / "open-library-v1.npz"
_SUBJECTS_PATH = _CATALOG_PATH.with_name("library-subjects-v1.npz")
_NON_TOPICS = frozenset({
    "biographical", "book", "books", "english", "english language",
    "fiction", "fiction in english", "general fiction", "general", "genre fiction", "history and criticism",
    "juvenile literature", "kindle ebooks", "kindle store", "kindle unlimited", "large type books",
    "literature", "literature fiction", "miscellanea", "non fiction", "nonfiction", "popular works",
    "social aspects", "study and teaching", "textbooks", "translations into english",
})
_ALIASES = {
    "juvenile fiction": "children s books", "children s fiction": "children s books",
    "mystery and detective stories": "mystery", "detective and mystery stories": "mystery",
    "mystery detective": "mystery",
    "thrillers suspense": "thriller", "thrillers": "thriller", "fantasy fiction": "fantasy",
    "romance fiction": "romance", "biographies memoirs": "biography",
    "graphic novels": "comics", "comic books strips": "comics", "comics graphic novels": "comics",
    "sci fi": "science fiction",
    "teen young adult": "young adult", "family life": "family", "families": "family",
    "romance contemporary": "contemporary romance", "romance historical": "historical romance",
}


def catalog_key(identity: str) -> int:
    """Compact, deterministic keys. The builder discards ambiguous identities."""
    return int.from_bytes(blake2b(identity.encode("utf-8"), digest_size=8).digest(), "little")


@lru_cache(maxsize=8192)
def topic_key(subject: str) -> str:
    label = canonical_part(subject)
    if not label or label in NOISE_SUBJECTS or label in _NON_TOPICS:
        return ""
    label = label.removesuffix(" general")
    if label == "fiction historical":
        return "historical fiction"
    label = label.removeprefix("fiction ")
    if len(label) < 3 or label in NOISE_SUBJECTS or label in _NON_TOPICS:
        return ""
    return _ALIASES.get(label, label)


@dataclass(frozen=True, slots=True, eq=False)
class LibrarySubjects:
    """One-based subject labels mapped to the topic hashes shared across sources."""

    keys: np.ndarray
    labels: np.ndarray
    topic_codes: tuple[int, ...]
    cue_keys: np.ndarray
    cue_labels: np.ndarray
    cue_weights: np.ndarray

    @classmethod
    def load(cls, path: Path) -> LibrarySubjects:
        wire = path.read_bytes()
        if sha256(wire).hexdigest() != SUBJECTS_SHA256:
            raise ValueError("Library subject checksum mismatch")
        with np.load(io.BytesIO(wire), allow_pickle=False) as archive:
            arrays = {k: archive[k] for k in archive.files}
        for values in arrays.values():
            values.setflags(write=False)
        topics = (0, *(int(k) for k in arrays["topics"]))
        return cls(
            arrays["keys"], arrays["labels"].T, topics,
            arrays["cue_keys"], arrays["cue_labels"].T, arrays["cue_weights"].T,
        )

    def lookup(self, key: np.uint64) -> tuple[int, ...]:
        i = int(self.keys.searchsorted(key))
        if i == len(self.keys) or self.keys[i] != key:
            return ()
        return tuple(self.topic_codes[k] for k in self.labels[i] if k)

    def _cues(self, source: str) -> tuple[tuple[int, float], ...]:
        key = np.uint64(catalog_key(source))
        i = int(self.cue_keys.searchsorted(key))
        if i == len(self.cue_keys) or self.cue_keys[i] != key:
            return ()
        return tuple(
            (self.topic_codes[label], int(weight) / 10_000)
            for label, weight in zip(self.cue_labels[i], self.cue_weights[i], strict=True) if label
        )

    def infer(self, identity: str) -> tuple[tuple[int, float], ...]:
        """Weak topic evidence only. Never use these associations to identify a book."""
        title, _, author = identity.partition("\x1f")
        if not title or not author:
            return ()
        words: dict[int, float] = {}
        for word in title_terms(title):
            for topic, strength in self._cues(f"word:{word}"):
                words[topic] = max(strength, words.get(topic, 0.0))
        best = sorted(words.items(), key=lambda item: (-item[1], item[0]))[:4]
        return self._cues(f"author:{author}") + tuple(best)


@dataclass(frozen=True, slots=True)
class CatalogWork:
    index: int | None
    labels: tuple[int, ...]
    length: int
    publisher: int
    library_topics: tuple[int, ...] = ()
    inferred: tuple[tuple[int, float], ...] = ()


@dataclass(frozen=True, slots=True, eq=False)
class OpenCatalog:
    """Binary search on a compact sorted index instead of a Python object per title."""

    keys: np.ndarray
    works: np.ndarray
    requires_id: np.ndarray
    labels: np.ndarray
    topic_codes: tuple[int, ...]
    lengths: np.ndarray
    publishers: np.ndarray
    links: np.ndarray
    library: LibrarySubjects | None = None

    @classmethod
    def load(cls, path: Path) -> OpenCatalog:
        wire = path.read_bytes()
        if sha256(wire).hexdigest() != CATALOG_SHA256:
            raise ValueError("Catalog checksum mismatch")
        with np.load(io.BytesIO(wire), allow_pickle=False) as archive:
            arrays = {k: archive[k] for k in archive.files}
        for values in arrays.values():
            values.setflags(write=False)
        topics = (0, *(int(k) for k in arrays["topic_keys"]))
        # Cache the bidirectional edge index in contiguous rows. Expanding
        # every link into Python objects would dwarf the compressed archive.
        edges = arrays["links"]
        links = np.concatenate((edges, edges[:, [1, 0, 2]])).T
        links = np.ascontiguousarray(links[:, np.argsort(links[0], kind="stable")])
        links.setflags(write=False)
        return cls(
            arrays["keys"], arrays["works"], arrays["requires_id"], arrays["labels"].T,
            topics, arrays["lengths"], arrays["publishers"],
            links,
        )

    def neighbors(self, index: int) -> tuple[tuple[int, float], ...]:
        start, stop = self.links[0].searchsorted(np.array([index, index + 1], dtype=np.uint32))
        return tuple((int(k), int(w) / 255) for k, w in self.links[1:, start:stop].T)

    def find(
        self, identity: str, keys: Iterable[tuple[str, ...]] = (), *, infer: bool = False,
    ) -> CatalogWork | None:
        key = np.uint64(catalog_key(identity))
        i = int(self.keys.searchsorted(key))
        known_ids = {k[2] for k in keys if len(k) == 3 and k[:2] == ("work", "openlibrary")}
        if len(known_ids) > 1:
            return None
        if i == len(self.keys) or self.keys[i] != key:
            topics = self.library.lookup(key) if self.library else ()
            hints = self.library.infer(identity) if infer and self.library and not topics else ()
            # The second source has no Open Library row or public list edges.
            return CatalogWork(None, (), 0, 0, topics, hints) if topics or hints else None
        token = f"OL{self.works[i]}W"
        # Title and author also identify a different record in the full
        # dump for some entries. Require an explicit matching ID for them.
        if (known_ids or self.requires_id[i]) and token not in known_ids:
            return None
        # Even a confirmed ID cannot disambiguate a title-only supplement.
        labels = tuple(int(code) for code in self.labels[i] if code)
        library = self.library if not self.requires_id[i] else None
        topics = library.lookup(key) if library else ()
        hints = library.infer(identity) if infer and library and not topics and not labels else ()
        return CatalogWork(
            i, labels, int(self.lengths[i]), int(self.publishers[i]), topics, hints,
        )

    def match(self, book: Mapping[str, Any], *, infer: bool = False) -> CatalogWork | None:
        return self.find(
            book_identity(book.get("title"), book.get("author")), _work_match_keys(book), infer=infer,
        )


@lru_cache(maxsize=1)
def load_open_catalog() -> OpenCatalog | None:
    try:
        catalog = OpenCatalog.load(_CATALOG_PATH)
    except (OSError, ValueError):
        LOGGER.warning("Open Library identity checks unavailable. Skipping public catalog evidence.")
        return None
    try:
        return replace(catalog, library=LibrarySubjects.load(_SUBJECTS_PATH))
    except (OSError, ValueError):
        LOGGER.warning("Seattle subject index unavailable. Using Open Library alone.")
        return catalog


def configured_open_catalog() -> OpenCatalog | None:
    return load_open_catalog() if settings.community_ratings_enabled else None
