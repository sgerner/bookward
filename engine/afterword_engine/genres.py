"""The short reader-facing genre list behind the Discover genre filters.

A filter value is either a curated genre ("group:Fantasy") or a raw subject. The
prefix keeps them apart, so saved views and links holding raw subjects ("fantasy")
keep matching only that subject. Nothing is stored: groups are derived on read.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from functools import lru_cache

from .subjects import normalize_subjects

GENRE_GROUP_PREFIX = "group:"

# Patterns run against a lower-cased subject with punctuation collapsed to spaces,
# so "Sci-Fi & Fantasy" is matched as "sci fi fantasy".
_FICTION_GENRES = {
    "Action & adventure": r"adventures?(?! travel)|adventurers",
    "Children's": r"children|childrens|juvenile|kids|picture books?",
    "Classics": r"classics?",
    "Comics & graphic novels": r"comics?|graphic novels?|manga",
    "Fantasy": r"fantasy|romantasy|fairy tales?|wizards|fae",
    "Historical fiction": r"historical fiction|fiction historical|historical romance|^historical$",
    "Horror": r"horror|ghost stories",
    "Humor": r"humou?r|humorous|comedy|satire",
    "LGBTQ+": r"lgbt|lgbtq|lgbtqia|queer|lesbian|gay",
    "Literary fiction": r"literary fiction|fiction literary|^literary$",
    "Mystery & thriller": r"mystery|mysteries|detective|thrillers?|suspense|crime fiction|^crime$",
    "Romance": r"romance|romantasy|love stories",
    "Science fiction": (
        r"science fiction|sci fi|scifi|science fantasy|ciencia ficcion|space opera"
        r"|space warfare|interplanetary voyages|life on other planets|cyberpunk"
    ),
    "Short stories": r"short stories|anthology|anthologies",
    "Young adult": r"young adults?|teens?",
}
# Skipped for books that read as fiction (unless also tagged nonfiction): novels often
# carry subjects such as "psychology" or "history".
_NONFICTION_GENRES = {
    "Arts & entertainment": r"^art$|arts entertainment|performing arts|^music$|photography",
    "Biography & memoir": r"biography|biographies|autobiography|memoirs?",
    "Business & money": (
        r"business|economics|finance|investing|investments|wealth|management"
        r"|leadership|entrepreneurship"
    ),
    "Food & cooking": r"cooking|cookery|cookbooks?",
    "Health & wellness": r"health|fitness|medicine|medical",
    "History": (
        r"^history(?! and criticism)|(?:world|european|american|u s|military|ancient"
        r"|modern) history"
    ),
    "Nonfiction": r"non ?fiction",
    "Philosophy & religion": (
        r"philosophy|religion|religious|spirituality|christianity|islam|buddhism"
    ),
    "Politics & society": (
        r"politics|political science|social science|sociology|current events"
    ),
    "Science & technology": (
        r"^science$|science nature|popular science|technology|mathematics|physics"
        r"|biology|computers|engineering"
    ),
    "Self-help & psychology": (
        r"self help|self improvement|self development|self actualization"
        r"|personal development|psychology"
    ),
    "Travel": r"^travel|adventure travel",
    "True crime": r"true crime",
}
# These say who a book is for, not whether it is fiction.
_AUDIENCES = frozenset({"Children's", "Young adult"})
_PATTERNS = {
    name: re.compile(rf"(?<![a-z0-9])(?:{pattern})(?![a-z0-9])")
    for name, pattern in (_FICTION_GENRES | _NONFICTION_GENRES).items()
}
# Shelves naming two genres at once. They count for both only when nothing
# else on the book says which of the two it is.
_COMBINED = {
    "science fiction fantasy": ("Science fiction", "Fantasy"),
    "sci fi fantasy": ("Science fiction", "Fantasy"),
    "speculative fiction": ("Science fiction", "Fantasy"),
    "kids young adults": ("Children's", "Young adult"),
}
_FICTION = re.compile(r"(?<![a-z])(?:fiction|novels?)(?![a-z])")
_NOT_PUNCTUATION = re.compile(r"[^a-z0-9]+")
# Machine tags naming a series or award; their words are not genres.
_IGNORED_PREFIXES = ("award:", "franchise:", "serie:", "universe:")


@lru_cache(maxsize=32_768)
def _classify(subject: str) -> tuple[frozenset[str], str, bool]:
    """Return the genres a subject names, its combined shelf, and if it says fiction."""

    lowered = subject.casefold()
    if lowered.startswith(_IGNORED_PREFIXES):
        return frozenset(), "", False
    key = _NOT_PUNCTUATION.sub(" ", lowered.replace("ó", "o").replace("'", "")).strip()
    fiction = bool(_FICTION.search(key.replace("non fiction", "nonfiction")))
    if key in _COMBINED:
        return frozenset(), key, fiction
    names = frozenset(name for name, pattern in _PATTERNS.items() if pattern.search(key))
    return names, "", fiction


@lru_cache(maxsize=32_768)
def _groups_for(subjects: tuple[str, ...]) -> tuple[str, ...]:
    names: set[str] = set()
    shelves: set[str] = set()
    fiction = False
    for subject in subjects:
        found, shelf, says_fiction = _classify(subject)
        names |= found
        fiction = fiction or says_fiction
        if shelf:
            shelves.add(shelf)
    for shelf in shelves:
        if names.isdisjoint(_COMBINED[shelf]):
            names.update(_COMBINED[shelf])
    fiction = fiction or not names.isdisjoint(_FICTION_GENRES.keys() - _AUDIENCES)
    if fiction and "Nonfiction" not in names:
        names -= _NONFICTION_GENRES.keys()
    if fiction and not names:
        # Providers often say only "Fiction"; keep those books findable.
        names.add("General fiction")
    return tuple(f"{GENRE_GROUP_PREFIX}{name}" for name in sorted(names))


def genre_groups(raw_subjects: Sequence[object]) -> tuple[str, ...]:
    """Curated genre filter values for a book's raw provider subjects."""

    return _groups_for(tuple(normalize_subjects(raw_subjects, limit=64)))
