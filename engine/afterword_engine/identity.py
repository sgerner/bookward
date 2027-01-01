"""Conservative identities used to keep read books out of recommendations."""

import hashlib
import itertools
import json
import math
import re
import threading
import time
import unicodedata
from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Literal
from urllib.parse import urlparse

from .isbn import canonical_isbn, isbn_parts
from .world_coverage import normalize_country


_WORKER_YIELD_SECONDS = 0.0002


_UNABRIDGED = re.compile(r"\s*\(\s*unabridged\s*\)\s*$", re.IGNORECASE)
_SERIES_WORD_NUMBER = (
    r"(?:one|two|three|four|five|six|seven|eight|nine|ten|"
    r"eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|"
    r"twenty(?:\s*-\s*(?:one|two|three|four|five|six|seven|eight|nine))?|"
    r"first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|"
    r"i{1,3}|iv|vi{0,3}|ix|x)"
)
_SERIES_NUMERIC_TOKEN = r"\d+(?:\.\d+)?(?:\s*[-–—]\s*\d+(?:\.\d+)?)?"
_SERIES_UNIT = r"books?|vols?\.?|volumes?"
_SERIES_NUMBER = rf"(?:{_SERIES_NUMERIC_TOKEN}|{_SERIES_WORD_NUMBER})"
_AUDIO_SERIES = re.compile(
    rf"^(?P<base>.+?)(?:\s*:\s*|\s+(?:-|–|—)\s+)(?P<series>[^:]+?),\s*(?P<unit>{_SERIES_UNIT})\s+#?\s*(?P<num>{_SERIES_NUMBER})\s*$",
    re.IGNORECASE,
)
_COLON_BOOK_OF_SERIES = re.compile(
    rf"^(?P<base>.+?)(?:\s*:\s*|\s+(?:-|–|—)\s+)(?P<unit>{_SERIES_UNIT})\s+#?\s*(?P<num>{_SERIES_NUMBER})\s+of\s+(?P<series>[^:()]+?)\s*$",
    re.IGNORECASE,
)
_PARENTHETICAL_SERIES = re.compile(
    rf"^(?P<base>.+?)\s*\(\s*(?:(?P<series>[^()]*?)(?:\s*[,;:\-–—]\s*|\s+))?"
    rf"(?:#\s*(?P<hash_num>{_SERIES_NUMERIC_TOKEN})|\b(?P<unit>{_SERIES_UNIT})\s+#?\s*(?P<unit_num>{_SERIES_NUMBER}))\s*\)\s*$",
    re.IGNORECASE,
)
_BARE_TRAILING_VOLUME = re.compile(
    rf"^(?P<base>.+?)(?:\s*[,;:\-–—]\s*|\s+)"
    rf"(?:#\s*(?P<hash_num>{_SERIES_NUMERIC_TOKEN})|\b(?P<unit>{_SERIES_UNIT})\s+#?\s*(?P<unit_num>{_SERIES_NUMBER}))\s*$",
    re.IGNORECASE,
)
_TRAILING_PAREN = re.compile(r"^(.*?)\s*\(([^()]+)\)\s*$")
_TITLE_SEPARATOR = re.compile(r"\s+(?:-|–|—)\s+|\s*:\s*")
_RIGHT_TITLE_SEPARATOR = re.compile(r"^(.*)(?:\s+(?:-|–|—)\s+|\s*:\s*)(.+?)\s*$")
_AUTHOR_SUFFIXES = {"jr", "sr", "ii", "iii", "iv", "v", "vi", "vii", "viii"}
_PRIMARY_ROLE_CLAUSE_RE = re.compile(
    r"^(?:goodreads\s+|primary\s+|original\s+|lead\s+)?(?:authors?|co-?authors?|writers?|creators?)$",
    re.IGNORECASE,
)
_SECONDARY_ROLE_CLAUSE_RE = re.compile(
    r"^(?:(?:series|general|volume|contributing|consulting|associate|managing|guest|anthology)\s+)?"
    r"(?:"
    r"translators?|translations?|translated(?:\s+by\b.*)?|trans\.?|tr\.?"
    r"|narrators?|narrations?|narrated(?:\s+by\b.*)?|readers?|read\s+by\b.*|performers?|performed(?:\s+by\b.*)?"
    r"|editors?|edited(?:\s+by\b.*)?|eds?\.?|compilers?|compiled(?:\s+by\b.*)?"
    r"|illustrators?|illustrations?|illustrated(?:\s+by\b.*)?|illus\.?"
    r"|artists?|cover\s+(?:artists?|illustrators?|design(?:ers?)?)|photographers?"
    r"|introduction(?:\s+by\b.*)?|introducers?|forewords?(?:\s+by\b.*)?|afterwords?(?:\s+by\b.*)?"
    r"|prefaces?(?:\s+by\b.*)?|commentary|commentators?|notes|annotations?|annotated(?:\s+by\b.*)?"
    r"|adapters?|adaptations?|adapted(?:\s+by\b.*)?|contributors?"
    r")$",
    re.IGNORECASE,
)
_ROLE_CLAUSE_SPLIT_RE = re.compile(r"\s*(?:,|;|&|/|\band\b)\s*", re.IGNORECASE)
_PAREN_GROUP_RE = re.compile(r"\(([^()]+)\)")
_AUTHOR_ROLE_NOTE = re.compile(r"\s*\((?:goodreads\s+)?author\)", re.IGNORECASE)
_AUTHOR_CONJUNCTION_SEPARATOR = re.compile(
    r"\s*(?:;|&|\||/|\band\b|\bwith\b)\s*",
    re.IGNORECASE,
)
_AUTHOR_COMMA_SEPARATOR = re.compile(r"\s*,\s*")
_AUTHOR_SEPARATOR = re.compile(
    r"\s*(?:,|;|&|/|\band\b|\bwith\b)\s*",
    re.IGNORECASE,
)
_ET_AL_SUFFIX_RE = re.compile(r"(?:\s*,?\s*\bet\s+al\.?)+\s*$", re.IGNORECASE)
_INVERTED_SURNAME_PARTICLES = frozenset(
    {"da", "de", "del", "della", "des", "di", "du", "el", "la", "le", "st", "van", "von"}
)
_INVERTED_COMPOUND_PARTICLES = frozenset(
    {("de", "la"), ("van", "der"), ("van", "den"), ("von", "der")}
)

_COAUTHOR_EXPLICIT_SEPARATOR = re.compile(
    r"(?:;|&|/|\band\b|\bwith\b)",
    re.IGNORECASE,
)
_BRACKETED_TAG = re.compile(r"\(([^()]+)\)|\[([^\[\]]+)\]")
_EXCLUDED_ROLE_HINT = re.compile(
    r"(?:translat|narrat|edit|illustrat|introduction|foreword|afterword)",
    re.IGNORECASE,
)
_LEADING_CREDIT_ROLE = re.compile(
    r"^(?:with\s+)?(?:(?:an?|the)\s+)?"
    r"(?:translat(?:ed|ion|or|ors)|narrat(?:ed|ion|or|ors)|"
    r"edit(?:ed|or|ors)|illustrat(?:ed|ions?|or|ors)|"
    r"introduction|foreword|afterword)\s+(?:by\b|:)"
    r"|^(?:translat(?:or|ors|ed)|narrat(?:or|ors)|edit(?:or|ors)|"
    r"illustrat(?:or|ors)|introduction|foreword|afterword)\s*:",
    re.IGNORECASE,
)
_TRAILING_CREDIT_ROLE = re.compile(
    r"(?:\s+[-–—]\s+|\s*:\s*)"
    r"(?:translator|narrator|editor|illustrator|introduction|foreword|afterword)s?\s*$",
    re.IGNORECASE,
)
_AUTHOR_TAG_NOTE = re.compile(
    r"\s*(?:\([^()]*(?:\b(?:goodreads\s+)?(?:co[-\s]?)?authors?\b|\bwriters?\b)[^()]*\)"
    r"|\[[^\[\]]*(?:\b(?:goodreads\s+)?(?:co[-\s]?)?authors?\b|\bwriters?\b)[^\[\]]*\])",
    re.IGNORECASE,
)
_PRE_NFKC_LATIN_MAP = str.maketrans({"\u013f": "l", "\u0140": "l"})
_LATIN_FOLD_DICT: dict[int, str] = {
    0x00E6: "ae",  # æ
    0x00F0: "d",   # ð
    0x00F8: "o",   # ø
    0x00FE: "th",  # þ
    0x0111: "d",   # đ
    0x0127: "h",   # ħ
    0x0131: "i",   # ı
    0x0138: "k",   # ĸ
    0x0142: "l",   # ł
    0x0149: "n",   # ŉ
    0x014B: "ng",  # ŋ
    0x0153: "oe",  # œ
    0x0167: "t",   # ŧ
    0x0180: "b",   # ƀ
    0x0183: "b",   # ƃ
    0x0188: "c",   # ƈ
    0x018C: "d",   # ƌ
    0x0192: "f",   # ƒ
    0x0199: "k",   # ƙ
    0x019A: "l",   # ƚ
    0x019E: "n",   # ƞ
    0x01A5: "p",   # ƥ
    0x01AD: "t",   # ƭ
    0x01B4: "y",   # ƴ
    0x01B6: "z",   # ƶ
    0x01E5: "g",   # ǥ
    0x0225: "z",   # ȥ
    0x0237: "j",   # ȷ
    0x023C: "c",   # ȼ
    0x023F: "s",   # ȿ
    0x0240: "z",   # ɀ
    0x0247: "e",   # ɇ
    0x0249: "j",   # ɉ
    0x024B: "q",   # ɋ
    0x024D: "r",   # ɍ
    0x024F: "y",   # ɏ
    0x0260: "g",   # ɠ
    0x0266: "h",   # ɦ
    0x0268: "i",   # ɨ
    0x026B: "l",   # ɫ
    0x026C: "l",   # ɬ
    0x026D: "l",   # ɭ
    0x0271: "m",   # ɱ
    0x0272: "n",   # ɲ
    0x0273: "n",   # ɳ
    0x0275: "o",   # ɵ
    0x027C: "r",   # ɼ
    0x027D: "r",   # ɽ
    0x027E: "r",   # ɾ
    0x0282: "s",   # ʂ
    0x0288: "t",   # ʈ
    0x0289: "u",   # ʉ
    0x028B: "v",   # ʋ
    0x02A0: "q",   # ʠ
    0x1E9C: "s",   # ẜ
    0x1E9D: "s",   # ẝ
    0x1EFB: "ll",  # ỻ
    0x1EFD: "v",   # ỽ
    0x1EFF: "y",   # ỿ
    0xA741: "k",   # ꝁ
    0xA743: "k",   # ꝃ
    0xA745: "k",   # ꝅ
    0xA749: "l",   # ꝉ
    0xA751: "p",   # ꝑ
    0xA753: "p",   # ꝓ
    0xA757: "q",   # ꝗ
    0xA759: "q",   # ꝙ
}
_NON_AUTHOR_KEYS = {
    "",
    "unknown",
    "unknown author",
    "various",
    "various authors",
    "anonymous",
    "n a",
    "na",
    "none",
    "null",
    "et al",
}
_SERIES_LABEL_NOUNS = {
    "series",
    "saga",
    "trilogy",
    "duology",
    "quartet",
    "quintet",
    "cycle",
    "chronicles",
    "chronicle",
    "sequence",
}
_GENERIC_SERIES_PLACEHOLDERS = _SERIES_LABEL_NOUNS | {
    "book",
    "books",
    "vol",
    "vols",
    "volume",
    "volumes",
}
_SERIES_WORD_TO_NUMBER: dict[str, str] = {
    "one": "1",
    "first": "1",
    "i": "1",
    "two": "2",
    "second": "2",
    "ii": "2",
    "three": "3",
    "third": "3",
    "iii": "3",
    "four": "4",
    "fourth": "4",
    "iv": "4",
    "five": "5",
    "fifth": "5",
    "v": "5",
    "six": "6",
    "sixth": "6",
    "vi": "6",
    "seven": "7",
    "seventh": "7",
    "vii": "7",
    "eight": "8",
    "eighth": "8",
    "viii": "8",
    "nine": "9",
    "ninth": "9",
    "ix": "9",
    "ten": "10",
    "tenth": "10",
    "x": "10",
    "eleven": "11",
    "twelve": "12",
    "thirteen": "13",
    "fourteen": "14",
    "fifteen": "15",
    "sixteen": "16",
    "seventeen": "17",
    "eighteen": "18",
    "nineteen": "19",
    "twenty": "20",
    "twenty one": "21",
    "twenty two": "22",
    "twenty three": "23",
    "twenty four": "24",
    "twenty five": "25",
    "twenty six": "26",
    "twenty seven": "27",
    "twenty eight": "28",
    "twenty nine": "29",
}
_SMALL_TITLE_WORDS = {
    "a",
    "an",
    "and",
    "as",
    "at",
    "by",
    "for",
    "from",
    "in",
    "into",
    "nor",
    "of",
    "on",
    "or",
    "the",
    "to",
    "with",
}
_OPEN_LIBRARY_WORK = re.compile(
    r"(?:^|/)works/(OL\d+W)(?:\.json)?(?:[/?#]|$)", re.IGNORECASE
)
_OPEN_LIBRARY_BARE_WORK = re.compile(r"^(OL\d+W)$", re.IGNORECASE)
_OPEN_LIBRARY_EDITION = re.compile(
    r"(?:^|/)books/[^/?#]+(?:\.json)?(?:[/?#]|$)|^OL\d+M$", re.IGNORECASE
)
_QUALITY_VERSION_NUMBER = re.compile(r"^candidate-quality-v(\d+)$", re.IGNORECASE)
_ISBN_VERIFIED_MIN_QUALITY_VERSION = 6
_ARTICLE_LED_SUBTITLE = re.compile(r"^(?:a|an|the)\b", re.IGNORECASE)
_NUMBERED_SERIES_SUBTITLE = re.compile(
    r"^(?:(?:a|an|the)\s+(?:one|two|three|four|five|six|seven|eight|nine|ten|"
    r"first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth)\b"
    r"|(?:book|part|vol(?:ume)?\.?|act|episode|chapter)\s+"
    r"(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten|"
    r"first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|"
    r"i{1,3}|iv|vi{0,3}|ix|x)\b)",
    re.IGNORECASE,
)
_PLURAL_COLLECTION_SUBTITLE = re.compile(
    r"^(?:\d+|two|three|four|five|six|seven|eight|nine|ten)\s+",
    re.IGNORECASE,
)
_COLLECTION_OR_OMNIBUS_SUBTITLE = re.compile(
    r"\b(?:omnibus|box(?:ed)?\s+set|trilogy|duology|quartet|quintet|complete\s+series)\b",
    re.IGNORECASE,
)
_EXPLICIT_GENRE_SUBTITLE = re.compile(
    r"^(?:"
    r"(?!the\b)(?:(?:a|an)\s+)?(?:[a-z0-9]+\s+){0,3}"
    r"(?:novel|novella|thriller|suspense|mystery|romance|whodunit|memoir|memoirs|biography|autobiography|fable)"
    r"(?:\s+(?:of|in|from|about|for)\b.*)?"
    r"|(?:a|an)\s+(?:[a-z0-9]+\s+){0,3}history(?:\s+(?:of|in|from)\b.*)?"
    r"|(?:(?:a|an)\s+(?:collection\s+of\s+)?|(?:short|selected|new\s+and\s+selected|personal|collected)\s+)?"
    r"(?:stories|essays|poems|poetry)(?:\s+(?:of|in|from|on|about)\b.*)?"
    r"|(?:a|an)\s+(?:[a-z0-9]+\s+){0,2}guide\s+to\b.*"
    r")$",
    re.IGNORECASE,
)
_EXPLICIT_EDITION_SUBTITLE = re.compile(
    r"^(?:"
    r"(?:[a-z0-9]+\s+){0,6}edition"
    r"|unabridged|abridged|audiobook|audio|large\s+print"
    r"|(?:trade\s+|mass\s+market\s+)?paperback|hardcover|ebook|kindle"
    r"|(?:movie|tv|television|film|media|netflix)\s+tie\s+in"
    r"|tie\s+in"
    r"|illustrated|annotated|revised|expanded|revised\s+and\s+expanded"
    r"|(?:the\s+)?complete\s+and\s+uncut|author\s+s\s+preferred\s+text"
    r"|\d+(?:st|nd|rd|th)\s+anniversary"
    r"|(?:(?:a|an|the)\s+)?(?:[a-z0-9]+\s+){0,8}book\s+club\s+(?:pick|selection)"
    r"|(?:(?:a|an|the)\s+)?(?:gma|good\s+morning\s+america|reese\s+s|read\s+with\s+jenna|jenna\s+bush\s+hager|oprah\s+s|today\s+show)\s+(?:pick|selection)"
    r"|(?:(?:a|an|the)\s+)?(?:(?:instant|1|no\s+1|number\s+(?:1|one)|new\s+york\s+times|nyt|national|international|usa\s+today|sunday\s+times|wall\s+street\s+journal|wsj|indie|amazon|global|worldwide|million\s+copy)\s+)*best\s*seller"
    r"|winner\s+of\s+the\s+(?:[a-z0-9]+\s+){1,5}(?:prize|award)"
    r"|(?:[a-z0-9]+\s+){1,5}(?:prize|award)\s+winner"
    r")$",
    re.IGNORECASE,
)
_TITLE_ALIAS_GROUPS = (
    ("1984", "nineteen eighty four"),
    ("2001", "two thousand one", "two thousand and one"),
    ("catch 22", "catch twenty two"),
    ("fahrenheit 451", "fahrenheit four hundred fifty one"),
    ("slaughterhouse 5", "slaughterhouse five"),
)
_TITLE_ALIASES: dict[str, tuple[str, ...]] = {
    alias: group
    for group in _TITLE_ALIAS_GROUPS
    for alias in group
}


def _row_value(item, key: str, default=""):
    """Read a field from either a dictionary or sqlite3.Row."""

    if type(item) is dict:
        return item.get(key, default)
    try:
        return item[key]
    except (IndexError, KeyError, TypeError):
        return default


def normalize_key(title: str, author: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", f"{title} {author}".lower()).strip()


def _without_leading_article(text: str) -> str:
    words = text.split()
    if len(words) >= 2 and words[0] in {"a", "an", "the"}:
        return " ".join(words[1:])
    return text


def _without_trailing_series_noun(text: str) -> str:
    words = text.split()
    if len(words) >= 2 and words[-1] in _SERIES_LABEL_NOUNS:
        return " ".join(words[:-1])
    return text


SeriesVolumeRole = Literal["core", "novella", "omnibus"]
MAX_SERIES_GAP_VOLUME = 100

# Three digits at most, so a trailing year ("Book 3 - 1984") is not a range end.
_SERIES_RANGE_RE = re.compile(r"^(\d{1,3}(?:\.\d+)?)\s*[-–—]\s*(\d{1,3}(?:\.\d+)?)$")


def _normalize_single_series_number(text: str) -> str | None:
    if re.fullmatch(r"\d+", text):
        return str(int(text))
    if re.fullmatch(r"\d+\.\d+", text):
        integer_part, frac_part = text.split(".", 1)
        frac_trimmed = frac_part.rstrip("0")
        return str(int(integer_part)) if not frac_trimmed else f"{int(integer_part)}.{frac_trimmed}"
    return None


def _normalize_series_number(raw: object) -> str | None:
    text = unicodedata.normalize("NFKC", str(raw or "")).strip().casefold()
    if not text:
        return None
    single = _normalize_single_series_number(text)
    if single is not None:
        return single
    range_match = _SERIES_RANGE_RE.fullmatch(text)
    if range_match:
        start_norm = _normalize_single_series_number(range_match.group(1))
        end_norm = _normalize_single_series_number(range_match.group(2))
        if start_norm is not None and end_norm is not None:
            try:
                if float(start_norm) < float(end_norm):
                    return f"{start_norm}-{end_norm}"
            except (TypeError, ValueError):
                return None
        return None
    word_key = canonical_part(text)
    return _SERIES_WORD_TO_NUMBER.get(word_key)


def classify_series_volume(volume: object) -> SeriesVolumeRole | None:
    """Classify a parsed series volume token as `core`, `novella`, or `omnibus`."""

    normalized = _normalize_series_number(volume)
    if not normalized:
        return None
    if "-" in normalized:
        return "omnibus"
    if "." in normalized:
        return "novella"
    try:
        numeric = int(normalized)
    except ValueError:
        return None
    return "core" if numeric > 0 else "novella"


def expand_series_volume_core_numbers(
    volume: object,
    *,
    max_volume: int = MAX_SERIES_GAP_VOLUME,
) -> tuple[int, ...]:
    """Expand a parsed volume token into the positive integer core volumes it covers."""

    normalized = _normalize_series_number(volume)
    if not normalized or max_volume < 1:
        return ()
    if "-" in normalized:
        start_str, end_str = normalized.split("-", 1)
        try:
            start_val = float(start_str)
            end_val = float(end_str)
        except ValueError:
            return ()
        lower = max(1, math.ceil(start_val))
        if lower > max_volume:
            return ()
        upper = min(math.floor(end_val), max_volume)
        if lower > upper:
            return ()
        return tuple(range(lower, upper + 1))
    if "." in normalized:
        return ()
    try:
        numeric = int(normalized)
    except ValueError:
        return ()
    if 1 <= numeric <= max_volume:
        return (numeric,)
    return ()


def _base_title_cores(base_raw: str) -> set[str]:
    cores: set[str] = set()
    candidates = [base_raw.strip()]
    current = base_raw.strip()
    while current:
        paren_match = _TRAILING_PAREN.match(current)
        if paren_match and _is_explicit_genre_or_edition_subtitle(paren_match.group(2)):
            stripped = paren_match.group(1).strip()
            if stripped and stripped != current:
                candidates.append(stripped)
                current = stripped
                continue
        right_match = _RIGHT_TITLE_SEPARATOR.match(current)
        if right_match and _is_explicit_genre_or_edition_subtitle(right_match.group(2)):
            stripped = right_match.group(1).strip()
            if stripped and stripped != current:
                candidates.append(stripped)
                current = stripped
                continue
        break
    for candidate in candidates:
        norm = canonical_part(candidate)
        if not norm:
            continue
        core = _without_leading_article(norm)
        cores.add(core)
        without_noun = _without_trailing_series_noun(core)
        if without_noun:
            cores.add(without_noun)
    return cores


def _series_matches_base_title(base_raw: str, series_raw: object) -> bool:
    base_cores = _base_title_cores(base_raw)
    if not base_cores:
        return False
    series_norm = canonical_part(series_raw)
    if not series_norm:
        return True
    series_core = _without_leading_article(series_norm)
    if series_core in _GENERIC_SERIES_PLACEHOLDERS:
        return True
    series_cores = {series_core}
    without_noun = _without_trailing_series_noun(series_core)
    if without_noun:
        series_cores.add(without_noun)
    return bool(base_cores & series_cores)


def _strip_repeated_series_parenthetical(value: str) -> str:
    match = _TRAILING_PAREN.match(value)
    if not match:
        return value
    base_raw = match.group(1).strip()
    paren_raw = match.group(2).strip()
    base_norm = canonical_part(base_raw)
    paren_norm = canonical_part(paren_raw)
    if not base_norm or not paren_norm:
        return value
    base_core = _without_leading_article(base_norm)
    paren_core = _without_leading_article(paren_norm)
    if paren_norm == base_norm or paren_core == base_core:
        return base_raw
    paren_words = paren_core.split()
    if (
        len(paren_words) >= 2
        and paren_words[-1] in _SERIES_LABEL_NOUNS
        and " ".join(paren_words[:-1]) == base_core
    ):
        return base_raw
    return value


def _identity_volume(match: re.Match[str], raw: str) -> str | None:
    """Return a single volume number; ranges and plural units stay in the title."""

    volume = _normalize_series_number(raw)
    unit = (match.group("unit") or "").strip().casefold().rstrip(".")
    return None if volume and ("-" in volume or unit.endswith("s")) else volume


def _strip_parenthetical_series(value: str) -> str:
    match = _PARENTHETICAL_SERIES.match(value)
    if not match:
        return value
    base_raw = (match.group("base") or "").strip()
    series_raw = (match.group("series") or "").strip()
    num_raw = match.group("hash_num") or match.group("unit_num") or ""
    volume = _identity_volume(match, num_raw)
    if not base_raw or not volume:
        return value
    if volume != "1" and _series_matches_base_title(base_raw, series_raw):
        return value
    return base_raw


def _strip_audio_series(value: str) -> str:
    match = _AUDIO_SERIES.match(value)
    if not match:
        return value
    base_raw = (match.group("base") or "").strip()
    series_raw = (match.group("series") or "").strip()
    volume = _identity_volume(match, match.group("num"))
    if not base_raw or not volume:
        return value
    if volume != "1" and _series_matches_base_title(base_raw, series_raw):
        return value
    return base_raw


def _strip_colon_book_of_series(value: str) -> str:
    match = _COLON_BOOK_OF_SERIES.match(value)
    if not match:
        return value
    base_raw = (match.group("base") or "").strip()
    volume = _identity_volume(match, match.group("num"))
    series_raw = (match.group("series") or "").strip()
    if not base_raw or not canonical_part(series_raw) or not volume:
        return value
    if volume != "1" and _series_matches_base_title(base_raw, series_raw):
        return value
    return base_raw


def _title_without_format_suffix(title: object) -> str:
    value = unicodedata.normalize("NFKC", str(title or "")).strip()
    while value:
        updated = _UNABRIDGED.sub("", value).strip()
        updated = _strip_parenthetical_series(updated).strip()
        updated = _strip_repeated_series_parenthetical(updated).strip()
        updated = _strip_audio_series(updated).strip()
        updated = _strip_colon_book_of_series(updated).strip()
        if updated == value:
            break
        value = updated
    return value


def _title_for_catalog_query(title: object) -> str:
    """Strip pure format/edition suffixes while preserving explicit volume numbers."""

    value = unicodedata.normalize("NFKC", str(title or "")).strip()
    while value:
        updated = _UNABRIDGED.sub("", value).strip()
        updated = _strip_repeated_series_parenthetical(updated).strip()
        if updated == value:
            break
        value = updated
    return value


@dataclass(frozen=True, slots=True)
class SeriesTitleInfo:
    base_title: str
    series_name: str
    volume: str | None
    volume_unit: str
    base_matches_series: bool
    volume_role: SeriesVolumeRole | None = None


def extract_series_info(title: object, *, ranges: bool = False) -> SeriesTitleInfo:
    """Parse explicit series name and volume markers without guessing unnumbered order.

    ``ranges`` also accepts omnibus volumes such as ``#1-3``. Keep it off for
    identity and matching: it would give a box set the identity of a single book.
    """

    text = str(title or "")
    if len(text) <= 512:
        return _cached_series_info(text, ranges)
    return _extract_series_info(text, ranges)


@lru_cache(maxsize=4096)
def _cached_series_info(title: str, ranges: bool) -> SeriesTitleInfo:
    return _extract_series_info(title, ranges)


def _extract_series_info(title: str, ranges: bool) -> SeriesTitleInfo:
    cleaned = unicodedata.normalize("NFKC", title).strip()
    while cleaned:
        next_cleaned = _UNABRIDGED.sub("", cleaned).strip()
        if next_cleaned == cleaned:
            break
        cleaned = next_cleaned
    if not cleaned:
        return SeriesTitleInfo("", "", None, "", False)

    for pattern, kind in (
        (_PARENTHETICAL_SERIES, "paren"),
        (_AUDIO_SERIES, "audio"),
        (_COLON_BOOK_OF_SERIES, "colon_of"),
        (_BARE_TRAILING_VOLUME, "bare"),
    ):
        match = pattern.match(cleaned)
        if not match:
            continue
        groups = match.groupdict()
        base_raw = (groups.get("base") or "").strip()
        series_raw = (groups.get("series") or "").strip()
        num_raw = groups.get("hash_num") or groups.get("unit_num") or groups.get("num") or ""
        volume = _normalize_series_number(num_raw)
        if not base_raw or not volume or ("-" in volume and not ranges):
            continue
        raw_unit = (groups.get("unit") or "#").strip().casefold().rstrip(".")
        # A plural unit only introduces a range: "Best Books 2020" is a title.
        if raw_unit in {"books", "vols", "volumes"} and "-" not in volume:
            continue
        unit = "vol" if raw_unit.startswith("vol") else "book" if raw_unit.startswith("book") else "#"
        series_clean = "" if canonical_part(series_raw) in _GENERIC_SERIES_PLACEHOLDERS else series_raw
        matches_base = _series_matches_base_title(base_raw, series_raw if kind != "bare" else "")
        return SeriesTitleInfo(
            base_title=base_raw,
            series_name=series_clean,
            volume=volume,
            volume_unit=unit,
            base_matches_series=matches_base,
            volume_role=classify_series_volume(volume),
        )

    paren_match = _TRAILING_PAREN.match(cleaned)
    if paren_match:
        base_raw = paren_match.group(1).strip()
        paren_raw = paren_match.group(2).strip()
        paren_norm = canonical_part(paren_raw)
        paren_core = _without_leading_article(paren_norm)
        paren_words = paren_core.split()
        if _strip_repeated_series_parenthetical(cleaned) != cleaned or (
            len(paren_words) >= 2
            and paren_words[-1] in _SERIES_LABEL_NOUNS
            and not _is_explicit_genre_or_edition_subtitle(paren_raw)
            and not re.search(r"\b(?:edition|collector|archive|classics?|translation|translated)\b", paren_raw, re.IGNORECASE)
        ):
            return SeriesTitleInfo(
                base_title=base_raw,
                series_name=paren_raw,
                volume=None,
                volume_unit="",
                base_matches_series=_series_matches_base_title(base_raw, paren_raw),
            )

    return SeriesTitleInfo(cleaned, "", None, "", False)


def format_series_name(raw_name: object) -> str:
    """Format a raw series label or `series:` tag into clean display text."""

    text = unicodedata.normalize("NFKC", str(raw_name or "")).strip()
    text = re.sub(r"^series\s*:\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s+", " ", text.replace("_", " ")).strip(" \t\r\n,;|_/-")
    if not text:
        return ""
    words = text.split()
    if len(words) >= 2 and words[-1].casefold() == "series":
        words = words[:-1]
        text = " ".join(words)
    has_alpha = any(ch.isalpha() for ch in text)
    if has_alpha and (text == text.lower() or text == text.upper()):
        styled: list[str] = []
        for idx, word in enumerate(text.split()):
            lower = word.casefold()
            if 0 < idx < len(words) - 1 and lower in _SMALL_TITLE_WORDS:
                styled.append(lower)
            else:
                styled.append(
                    re.sub(
                        r"[A-Za-zÀ-ÖØ-öø-ÿ]+",
                        lambda m: m.group(0)[:1].upper() + m.group(0)[1:].lower(),
                        word,
                    )
                )
        text = " ".join(styled)
    return text[:96].strip()


_SERIES_KEY_VOLUME_SUFFIX_RE = re.compile(
    r"\s*(?:#\s*[0-9]+(?:\.[0-9]+)?(?:-[0-9]+(?:\.[0-9]+)?)?|"
    r"(?:book|vol\.?|volume|part)\s+[0-9ivxlcdm]+(?:\.[0-9]+)?(?:-[0-9]+(?:\.[0-9]+)?)?|"
    r"(?:books|vols\.?|volumes)\s+[0-9]+(?:\.[0-9]+)?-[0-9]+(?:\.[0-9]+)?)\s*$",
    re.IGNORECASE,
)
_GENERIC_VOLUME_ONLY_RE = re.compile(
    r"^(?:books?|vols?\.?|volumes?|part)\s+[0-9ivxlcdm]+(?:\.[0-9]+)?(?:-[0-9]+(?:\.[0-9]+)?)?$",
    re.IGNORECASE,
)
_LABEL_GENERIC_VOLUME_RE = re.compile(
    r"^(?:Book|Vol\.)\s+([0-9ivxlcdm]+(?:\.[0-9]+)?(?:-[0-9]+(?:\.[0-9]+)?)?)$",
    re.IGNORECASE,
)
_LABEL_NAMED_VOLUME_RE = re.compile(
    r"^(.+?)\s+#([0-9ivxlcdm]+(?:\.[0-9]+)?(?:-[0-9]+(?:\.[0-9]+)?)?)$",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class DerivedSeriesMetadata:
    series_label: str | None
    series_name: str | None
    series_volume: str | None
    is_standalone: bool
    series_role: SeriesVolumeRole | None = None


def derive_series_metadata_from_label(series_label: object) -> DerivedSeriesMetadata:
    """Parse structured series metadata from an already-derived `series_label` string."""

    clean = str(series_label).strip() if isinstance(series_label, str) else ""
    if not clean:
        return DerivedSeriesMetadata(
            series_label=None,
            series_name=None,
            series_volume=None,
            is_standalone=True,
            series_role=None,
        )
    generic_match = _LABEL_GENERIC_VOLUME_RE.fullmatch(clean)
    if generic_match:
        volume = generic_match.group(1)
        return DerivedSeriesMetadata(
            series_label=clean,
            series_name=None,
            series_volume=volume,
            is_standalone=False,
            series_role=classify_series_volume(volume),
        )
    named_match = _LABEL_NAMED_VOLUME_RE.fullmatch(clean)
    if named_match:
        volume = named_match.group(2)
        return DerivedSeriesMetadata(
            series_label=clean,
            series_name=named_match.group(1).strip() or None,
            series_volume=volume,
            is_standalone=False,
            series_role=classify_series_volume(volume),
        )
    return DerivedSeriesMetadata(
        series_label=clean,
        series_name=clean,
        series_volume=None,
        is_standalone=False,
        series_role=None,
    )


def derive_series_metadata(title: object, raw_subjects: object = None) -> DerivedSeriesMetadata:
    """Derive structured series metadata and read-only badge from title markers or `series:` tags."""

    from .subjects import extract_series_subjects

    info = extract_series_info(title, ranges=True)
    tag_series_name = ""
    tag_volume: str | None = None
    for raw_tag in extract_series_subjects(raw_subjects, limit=2):
        tag_body = re.sub(r"^series\s*:\s*", "", raw_tag, flags=re.IGNORECASE).strip()
        tag_info = extract_series_info(tag_body, ranges=True)
        if tag_info.volume and (tag_info.series_name or tag_info.base_title):
            tag_series_name = format_series_name(tag_info.series_name or tag_info.base_title)
            tag_volume = tag_info.volume
            break
        formatted = format_series_name(tag_body)
        if formatted:
            tag_series_name = formatted
            break

    series_display = format_series_name(info.series_name) or tag_series_name
    volume = info.volume or tag_volume
    series_name = series_display or None
    series_volume = volume or None
    if series_display and volume:
        series_label: str | None = f"{series_display} #{volume}"
    elif volume:
        prefix = "Vol." if info.volume_unit == "vol" else "Book"
        series_label = f"{prefix} {volume}"
    elif series_display:
        series_label = series_display
    else:
        series_label = None
    return DerivedSeriesMetadata(
        series_label=series_label,
        series_name=series_name,
        series_volume=series_volume,
        is_standalone=series_name is None and series_volume is None,
        series_role=classify_series_volume(series_volume),
    )


def derive_series_label(title: object, raw_subjects: object = None) -> str | None:
    """Derive a stateless read-only series badge from title markers or `series:` tags."""

    return derive_series_metadata(title, raw_subjects).series_label


def canonical_series_key(series_name: object = None, *, series_label: object = None) -> str:
    """Canonicalize a series name or badge using the same rules as discovery slate variety."""

    raw = str(series_name or "").strip() or str(series_label or "").strip()
    if not raw:
        return ""
    normalized = unicodedata.normalize("NFKC", raw).strip()
    if not normalized or _GENERIC_VOLUME_ONLY_RE.fullmatch(normalized):
        return ""
    stripped = _SERIES_KEY_VOLUME_SUFFIX_RE.sub("", normalized).strip()
    return canonical_part(stripped)


_SERIES_STARTER_NUMERIC_RE = re.compile(r"^\d+(?:\.\d+)?$")


def is_series_starter_volume(series_volume: object) -> bool:
    """Return True when `series_volume` parses as numeric 1 (e.g. '1', '1.0'), excluding novellas like '0.5' or '1.5'."""

    if series_volume is None:
        return False
    raw = str(series_volume).strip()
    if not raw or not _SERIES_STARTER_NUMERIC_RE.fullmatch(raw):
        return False
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return False
    return value == 1.0


# A title can end in the first volume of a subseries while an earlier
# parenthesis or a catalog tag names another volume. Scan explicit
# markers only, without altering the title used for work matching.
_SERIES_VOLUME_MARKER = re.compile(
    rf"(?<!\w)(?:#\s*(?P<hash_num>{_SERIES_NUMERIC_TOKEN})"
    rf"|(?P<unit>{_SERIES_UNIT})\s+#?\s*(?P<unit_num>{_SERIES_NUMBER}))"
    r"(?=\s*(?:$|[();,:]|\bof\b))",
    re.IGNORECASE,
)


def _contains_later_or_special_volume(text: str) -> bool:
    for marker in _SERIES_VOLUME_MARKER.finditer(unicodedata.normalize("NFKC", text)):
        raw = marker["hash_num"] or marker["unit_num"]
        if len(raw) > 120:
            continue
        volume = _normalize_series_number(raw)
        if not volume:
            continue
        unit = (marker["unit"] or "").casefold().rstrip(".")
        if unit in {"books", "vols", "volumes"} and "-" not in volume:
            continue
        if not is_series_starter_volume(volume):
            return True
    return False


def has_nonstarter_series_evidence(title: object, raw_subjects: object = None) -> bool:
    """Find conflicting explicit series numbers without changing the display label."""
    from .subjects import extract_series_subjects

    return _contains_later_or_special_volume(str(title or "")) or any(
        _contains_later_or_special_volume(tag)
        for tag in extract_series_subjects(raw_subjects, limit=None)
    )


def _series_volume_bounds(volume: str) -> tuple[float, float] | None:
    normalized = _normalize_series_number(volume)
    if not normalized:
        return None
    if "-" in normalized:
        start_str, end_str = normalized.split("-", 1)
        try:
            return (float(start_str), float(end_str))
        except (TypeError, ValueError):
            return None
    try:
        numeric = float(normalized)
        return (numeric, numeric)
    except (TypeError, ValueError):
        return None


def _series_volume_sort_key(volume: str) -> tuple[int, float, str]:
    bounds = _series_volume_bounds(volume)
    if bounds is not None:
        return (1, bounds[1], volume)
    return (0, 0.0, volume)


def _series_entry_volume_sort_key(volume: str | None) -> tuple[int, float, float, str]:
    if not volume:
        return (1, 0.0, 0.0, "")
    bounds = _series_volume_bounds(volume)
    if bounds is not None:
        return (0, bounds[0], bounds[1], volume)
    return (1, 0.0, 0.0, volume)


def compute_missing_core_volumes(
    volumes: Iterable[str],
    *,
    max_volume: int = MAX_SERIES_GAP_VOLUME,
) -> tuple[str, ...]:
    """Return sorted missing core volume numbers from 1 through the highest covered core volume."""

    covered: set[int] = set()
    for volume in volumes:
        covered.update(expand_series_volume_core_numbers(volume, max_volume=max_volume))
    if not covered:
        return ()
    highest = max(covered)
    return tuple(str(num) for num in range(1, highest + 1) if num not in covered)


@dataclass(frozen=True, slots=True)
class StartedSeriesEntry:
    display_name: str
    volumes: tuple[str, ...]
    author_keys: frozenset[str]

    @property
    def latest_volume(self) -> str | None:
        if not self.volumes:
            return None
        return max(self.volumes, key=_series_volume_sort_key)

    @property
    def missing_volumes(self) -> tuple[str, ...]:
        return compute_missing_core_volumes(self.volumes)


def is_series_key_muted(
    series_key: str,
    candidate_author_keys: Collection[str],
    muted_series: Sequence[Mapping[str, Any]] | None,
    *,
    include_label_mode: bool = False,
) -> bool:
    """Return True if `series_key` matches a muted series entry (with single-word author guard)."""

    clean_key = canonical_series_key(series_key)
    if not clean_key or not muted_series:
        return False
    is_single_word = len(clean_key.split()) == 1
    folded_candidate_authors: set[str] | None = None
    for entry in muted_series:
        if not isinstance(entry, Mapping):
            continue
        if (
            not include_label_mode
            and str(entry.get("mode") or "").strip().casefold() == "label"
        ):
            continue
        entry_key = canonical_series_key(entry.get("key") or entry.get("name"))
        if entry_key != clean_key:
            continue
        if not is_single_word:
            return True
        raw_entry_authors = entry.get("author_keys")
        if not isinstance(raw_entry_authors, Iterable) or isinstance(
            raw_entry_authors, (str, bytes)
        ):
            continue
        entry_authors = {
            _folded_author_match_key(author_key) or str(author_key).strip().casefold()
            for author_key in raw_entry_authors
            if str(author_key or "").strip()
        }
        if not entry_authors:
            continue
        if folded_candidate_authors is None:
            folded_candidate_authors = {
                _folded_author_match_key(author_key) or str(author_key).strip().casefold()
                for author_key in candidate_author_keys
                if str(author_key or "").strip()
            }
        if folded_candidate_authors & entry_authors:
            return True
    return False


@dataclass(frozen=True, slots=True)
class StartedSeriesIndex:
    """Stateless lookup of series already started in the reader's local `reads` table."""

    entries: Mapping[str, StartedSeriesEntry]
    eponymous_titles: Mapping[str, StartedSeriesEntry]

    @classmethod
    def empty(cls) -> "StartedSeriesIndex":
        return cls(entries={}, eponymous_titles={})

    def without_muted(
        self,
        muted_series: Sequence[Mapping[str, Any]] | None,
    ) -> "StartedSeriesIndex":
        if not muted_series or (not self.entries and not self.eponymous_titles):
            return self
        entries = {
            key: entry
            for key, entry in self.entries.items()
            if not is_series_key_muted(key, entry.author_keys, muted_series)
        }
        eponymous_titles = {
            key: entry
            for key, entry in self.eponymous_titles.items()
            if not is_series_key_muted(key, entry.author_keys, muted_series)
        }
        return StartedSeriesIndex(entries=entries, eponymous_titles=eponymous_titles)

    @classmethod
    def from_reads(
        cls,
        reads,
        include_excluded: bool = False,
        *,
        muted_series: Sequence[Mapping[str, Any]] | None = None,
    ) -> "StartedSeriesIndex":
        explicit_display: dict[str, str] = {}
        explicit_volumes: dict[str, list[str]] = {}
        explicit_authors: dict[str, set[str]] = {}

        title_display: dict[str, str] = {}
        title_authors: dict[str, set[str]] = {}

        for read in reads:
            if not isinstance(read, Mapping):
                continue
            if not include_excluded and bool(read.get("exclude_from_recommendations")):
                continue
            title = read.get("title")
            raw_subjects = read.get("genres") or read.get("subjects")
            meta = derive_series_metadata(title, raw_subjects)
            author_keys = book_row_author_identity_keys_readonly(read)
            if meta.series_name:
                series_key = canonical_series_key(meta.series_name, series_label=meta.series_label)
                if series_key:
                    explicit_display.setdefault(series_key, meta.series_name)
                    if meta.series_volume:
                        explicit_volumes.setdefault(series_key, []).append(meta.series_volume)
                    explicit_authors.setdefault(series_key, set()).update(author_keys)
            else:
                info = extract_series_info(title)
                base_display = format_series_name(info.base_title)
                base_key = canonical_series_key(base_display)
                if base_key and author_keys:
                    title_display.setdefault(base_key, base_display)
                    title_authors.setdefault(base_key, set()).update(author_keys)

        entries = {
            key: StartedSeriesEntry(
                display_name=explicit_display[key],
                volumes=tuple(dict.fromkeys(explicit_volumes.get(key, ()))),
                author_keys=frozenset(explicit_authors.get(key, ())),
            )
            for key in explicit_display
        }
        eponymous_titles = {
            key: StartedSeriesEntry(
                display_name=title_display[key],
                volumes=(),
                author_keys=frozenset(title_authors.get(key, ())),
            )
            for key in title_display
            if key not in entries
        }
        index = cls(entries=entries, eponymous_titles=eponymous_titles)
        if muted_series:
            return index.without_muted(muted_series)
        return index

    def missing_volumes(self, series_key: str) -> tuple[str, ...]:
        entry = self.entries.get(series_key)
        if entry is None:
            return ()
        return entry.missing_volumes

    def match_candidate(
        self,
        item: Mapping[str, Any],
        *,
        series_name: str | None = None,
        series_label: str | None = None,
    ) -> tuple[bool, str | None]:
        """Return `(is_continuation, explainable_context)` for a candidate book."""

        if not self.entries and not self.eponymous_titles:
            return False, None
        series_key = canonical_series_key(series_name, series_label=series_label)
        if not series_key:
            return False, None
        candidate_authors = book_row_author_identity_keys_readonly(item)
        is_single_word = len(series_key.split()) == 1

        entry = self.entries.get(series_key)
        if entry is not None:
            if is_single_word and not (candidate_authors & entry.author_keys):
                return False, None
            display = (series_name or "").strip() or entry.display_name
            latest_volume = entry.latest_volume
            if latest_volume:
                return True, f"Continues {display} (read #{latest_volume})"
            return True, f"Continues {display}"

        fallback = self.eponymous_titles.get(series_key)
        if fallback is not None and candidate_authors and (candidate_authors & fallback.author_keys):
            display = (series_name or "").strip() or fallback.display_name
            return True, f"Continues {display}"

        return False, None


def canonical_part(value: object) -> str:
    """Canonicalize text into stable lowercase alphanumeric word tokens."""

    text = str(value or "")
    if len(text) <= 512:
        return _cached_canonical_part(text)
    return _canonical_part(text)


@lru_cache(maxsize=8192)
def _cached_canonical_part(value: str) -> str:
    return _canonical_part(value)


def _canonical_part(value: str) -> str:
    value = unicodedata.normalize("NFKC", value).casefold()
    # Treat punctuation as spacing. This makes initials such as "N. K." and
    # "N K" equivalent without merging adjacent substantive words.
    chars = [char if (char.isalnum() or char.isspace()) else " " for char in value]
    return " ".join("".join(chars).split())


def _fold_latin_chars(value: str, *, preserve_syntax: bool) -> str:
    if value.isascii():
        lowered = value.lower()
        if preserve_syntax:
            return lowered
        chars = [ch if (ch.isalnum() or ch.isspace()) else " " for ch in lowered]
        return " ".join("".join(chars).split())

    preprocessed = value.translate(_PRE_NFKC_LATIN_MAP)
    compat = unicodedata.normalize("NFKC", preprocessed).casefold()
    decomposed = unicodedata.normalize("NFD", compat)
    out: list[str] = []
    in_latin = False
    for char in decomposed:
        code = ord(char)
        if code < 128:
            in_latin = "a" <= char <= "z"
            out.append(char)
            continue
        if unicodedata.category(char) == "Mn":
            if not in_latin:
                out.append(char)
            continue
        mapped = _LATIN_FOLD_DICT.get(code)
        if mapped is not None:
            in_latin = True
            out.append(mapped)
            continue
        in_latin = char.isalpha() and (
            0x00C0 <= code <= 0x02AF
            or 0x1E00 <= code <= 0x1EFF
            or 0x2C60 <= code <= 0x2C7F
            or 0xA720 <= code <= 0xA7FF
        )
        out.append(char)

    folded = "".join(out)
    if not folded.isascii():
        folded = unicodedata.normalize("NFC", folded)
    if preserve_syntax:
        return folded
    chars = [ch if (ch.isalnum() or ch.isspace()) else " " for ch in folded]
    return " ".join("".join(chars).split())


@lru_cache(maxsize=8192)
def _cached_fold_latin_part(value: str) -> str:
    return _fold_latin_chars(value, preserve_syntax=False)


def fold_latin_part(value: object) -> str:
    """Fold Latin diacritics, strokes, and ligatures per UAX #15 into word tokens."""

    text = str(value or "")
    if len(text) <= 512:
        return _cached_fold_latin_part(text)
    return _fold_latin_chars(text, preserve_syntax=False)


@lru_cache(maxsize=4096)
def _cached_fold_latin_syntax(value: str) -> str:
    return _fold_latin_chars(value, preserve_syntax=True)


def _fold_latin_syntax(value: str) -> str:
    if len(value) <= 512:
        return _cached_fold_latin_syntax(value)
    return _fold_latin_chars(value, preserve_syntax=True)


def book_catalog_title_identity_key(value: object) -> str:
    """Return a full catalog title key after removing only known format suffixes.

    The suffix rules cover parenthetical series numbering and common audiobook
    labels. The function deliberately keeps all substantive title and subtitle
    words, so ``Dune`` and ``Dune: Messiah`` remain distinct, and normalizes
    series-named Volume 2+ markers (e.g. ``Heartstopper (Heartstopper, #2)`` and
    ``Heartstopper (Vol. 2)``) to a shared volume-scoped key.
    """

    text = str(value or "")
    if len(text) <= 512:
        return _cached_catalog_title_identity_key(text)
    return _book_catalog_title_identity_key(text)


@lru_cache(maxsize=4096)
def _cached_catalog_title_identity_key(value: str) -> str:
    return _book_catalog_title_identity_key(value)


def _book_catalog_title_identity_key(value: str) -> str:
    series_info = extract_series_info(value)
    if (
        series_info.volume
        and series_info.volume != "1"
        and series_info.base_matches_series
    ):
        base_canon = canonical_part(_title_without_format_suffix(series_info.base_title))
        if base_canon:
            return canonical_part(f"{base_canon} volume {series_info.volume}")
    return canonical_part(_title_without_format_suffix(value))


def book_canonical_author_key(value: object) -> str:
    """Return the canonical author component shared with ``book_identity``."""

    text = str(value or "")
    if len(text) <= 512:
        return _cached_canonical_author(text)
    return _canonical_author(text)


@lru_cache(maxsize=4096)
def _cached_canonical_author(value: str) -> str:
    return _canonical_author(value)


def _canonical_author(value: object) -> str:
    tokens = canonical_part(value).split()
    # Initials are equivalent with or without separators: R.F. Kuang and
    # R. F. Kuang both become "rf kuang".
    initials = []
    while tokens and len(tokens[0]) == 1:
        initials.append(tokens.pop(0))
    if initials:
        tokens.insert(0, "".join(initials))
    return " ".join(tokens)


@lru_cache(maxsize=4096)
def _cached_author_match_key(value: str) -> str:
    return _uncached_author_match_key(value)


def _uncached_author_match_key(value: object) -> str:
    tokens = book_canonical_author_key(value).split()
    while len(tokens) >= 2 and tokens[-2:] == ["et", "al"]:
        tokens = tokens[:-2]
    while tokens and tokens[-1] in _AUTHOR_SUFFIXES:
        tokens.pop()
    return " ".join(tokens)


def _author_match_key(value: object) -> str:
    """Normalize harmless generational suffix differences in author names."""

    text = str(value or "")
    if len(text) <= 512:
        return _cached_author_match_key(text)
    return _uncached_author_match_key(text)


def book_author_identity_key(value: object) -> str:
    """Return a normalized author key for bounded catalog lookups."""

    return _author_match_key(value)


def _classify_role_paren(inner: str) -> str | None:
    """Return 'primary', 'secondary', or None for parenthetical content."""

    clauses = [part.strip() for part in _ROLE_CLAUSE_SPLIT_RE.split(inner) if part.strip()]
    if not clauses:
        return None
    saw_primary = False
    saw_secondary = False
    for clause in clauses:
        if _PRIMARY_ROLE_CLAUSE_RE.match(clause):
            saw_primary = True
        elif _SECONDARY_ROLE_CLAUSE_RE.match(clause):
            saw_secondary = True
        else:
            return None
    if saw_primary:
        return "primary"
    if saw_secondary:
        return "secondary"
    return None


def _strip_and_classify_contributor_roles(text: str) -> tuple[str, bool, bool]:
    """Return ``(cleaned_text, is_secondary, saw_any_role)`` for a contributor segment."""

    if "(" not in text:
        cleaned = _ET_AL_SUFFIX_RE.sub("", text).strip()
        return " ".join(cleaned.split()), False, False
    saw_primary = False
    saw_secondary = False

    def _replace(match: re.Match[str]) -> str:
        nonlocal saw_primary, saw_secondary
        kind = _classify_role_paren(match.group(1))
        if kind == "primary":
            saw_primary = True
            return " "
        if kind == "secondary":
            saw_secondary = True
            return " "
        return match.group(0)

    stripped = _PAREN_GROUP_RE.sub(_replace, text)
    stripped = _ET_AL_SUFFIX_RE.sub("", stripped).strip()
    cleaned = " ".join(stripped.split())
    is_secondary = saw_secondary and not saw_primary
    return cleaned, is_secondary, (saw_primary or saw_secondary)


def _split_outside_parens(text: str, sep_re: re.Pattern[str]) -> list[str]:
    if "(" not in text:
        return [part.strip() for part in sep_re.split(text) if part.strip()]
    masked_chars: list[str] = []
    depth = 0
    for ch in text:
        if ch == "(":
            depth += 1
            masked_chars.append("\x00")
        elif ch == ")" and depth > 0:
            depth -= 1
            masked_chars.append("\x00")
        elif depth > 0:
            masked_chars.append("\x00")
        else:
            masked_chars.append(ch)
    masked = "".join(masked_chars)
    parts: list[str] = []
    start = 0
    for match in sep_re.finditer(masked):
        piece = text[start : match.start()].strip()
        if piece:
            parts.append(piece)
        start = match.end()
    tail = text[start:].strip()
    if tail:
        parts.append(tail)
    return parts


def _looks_like_inverted_author_pair(
    key0: str,
    has_role0: bool,
    key1: str,
    is_secondary1: bool = False,
) -> bool:
    if has_role0 or not key0 or not key1:
        return False
    if key0 in _NON_AUTHOR_KEYS or key1 in _NON_AUTHOR_KEYS:
        return False
    words0 = key0.split()
    surname_ok = (
        len(words0) == 1
        or (len(words0) == 2 and words0[0] in _INVERTED_SURNAME_PARTICLES)
        or (len(words0) == 3 and (words0[0], words0[1]) in _INVERTED_COMPOUND_PARTICLES)
    )
    if not surname_ok:
        return False
    words1 = key1.split()
    non_initial_count = len(words1)
    while non_initial_count > 1 and len(words1[non_initial_count - 1]) == 1:
        non_initial_count -= 1
    if is_secondary1:
        return non_initial_count == 1
    return non_initial_count <= 2


def _iter_classified_contributors(raw_value: object) -> list[tuple[str, str, bool]]:
    """Return ``(match_key, clean_display, is_secondary)`` tuples for a contributor string."""

    raw_text = unicodedata.normalize("NFKC", str(raw_value or "")).strip()
    if not raw_text:
        return []
    raw_text = _ET_AL_SUFFIX_RE.sub("", raw_text).strip()
    if not raw_text:
        return []
    results: list[tuple[str, str, bool]] = []
    for conj_chunk in _split_outside_parens(raw_text, _AUTHOR_CONJUNCTION_SEPARATOR):
        comma_parts = _split_outside_parens(conj_chunk, _AUTHOR_COMMA_SEPARATOR)
        if not comma_parts:
            continue
        parsed_parts: list[tuple[str, bool, bool]] = []
        for raw_part in comma_parts:
            cleaned, is_sec, saw_role = _strip_and_classify_contributor_roles(raw_part)
            if not cleaned:
                continue
            suffix_token = cleaned.rstrip(".").casefold()
            if suffix_token in _AUTHOR_SUFFIXES and parsed_parts:
                prev_clean, prev_sec, prev_saw_role = parsed_parts[-1]
                # A role note placed after ", Jr." applies to the preceding contributor.
                if saw_role:
                    merged_sec = (prev_sec or is_sec) and not (
                        (prev_saw_role and not prev_sec) or (saw_role and not is_sec)
                    )
                    parsed_parts[-1] = (prev_clean, merged_sec, True)
                continue
            parsed_parts.append((cleaned, is_sec, saw_role))
        if not parsed_parts:
            continue
        if len(parsed_parts) == 1:
            cleaned, is_sec, _ = parsed_parts[0]
            key = _author_match_key(cleaned)
            if key and key not in _NON_AUTHOR_KEYS:
                results.append((key, cleaned, is_sec))
            continue
        if len(parsed_parts) == 2:
            (clean0, _sec0, saw_role0), (clean1, sec1, _saw_role1) = parsed_parts
            key0 = _author_match_key(clean0)
            key1 = _author_match_key(clean1)
            if _looks_like_inverted_author_pair(
                key0, saw_role0, key1, is_secondary1=sec1
            ):
                combined_label = f"{clean0}, {clean1}"
                combined_key = _author_match_key(f"{clean1} {clean0}")
                if combined_key and combined_key not in _NON_AUTHOR_KEYS:
                    results.append((combined_key, combined_label, sec1))
                continue
        for cleaned, is_sec, _ in parsed_parts:
            key = _author_match_key(cleaned)
            if key and key not in _NON_AUTHOR_KEYS:
                results.append((key, cleaned, is_sec))
    return results


def _book_author_identity_keys_uncached(*values: object) -> set[str]:
    primary_keys: set[str] = set()
    secondary_keys: set[str] = set()
    for raw_value in values:
        for key, _label, is_secondary in _iter_classified_contributors(raw_value):
            if is_secondary:
                secondary_keys.add(key)
            else:
                primary_keys.add(key)
    return primary_keys if primary_keys else secondary_keys


@lru_cache(maxsize=4096)
def _cached_book_author_identity_keys(values: tuple[str, ...]) -> frozenset[str]:
    return frozenset(_book_author_identity_keys_uncached(*values))


def _author_identity_keys_readonly(*values: object) -> frozenset[str] | set[str]:
    if len(values) <= 4 and all(
        value is None or (type(value) is str and len(value) <= 512)
        for value in values
    ):
        normalized = tuple("" if value is None else value for value in values)
        return _cached_book_author_identity_keys(normalized)
    return _book_author_identity_keys_uncached(*values)


def book_author_identity_keys(*values: object) -> set[str]:
    """Return normalized contributor keys for primary and secondary author fields."""

    return set(_author_identity_keys_readonly(*values))


def _clean_author_display(value: object) -> str:
    """Return a display-safe contributor string without role notes or trailing et al."""

    text = unicodedata.normalize("NFKC", str(value or "")).strip()
    if not text:
        return ""
    cleaned, _is_secondary, _saw_role = _strip_and_classify_contributor_roles(text)
    return cleaned


def _classified_author_display_pairs_uncached(
    raw_value: object,
) -> tuple[tuple[tuple[str, str], ...], tuple[tuple[str, str], ...]]:
    primary_pairs: list[tuple[str, str]] = []
    secondary_pairs: list[tuple[str, str]] = []
    for key, label, is_secondary in _iter_classified_contributors(raw_value):
        if is_secondary:
            secondary_pairs.append((key, label))
        else:
            primary_pairs.append((key, label))
    return tuple(primary_pairs), tuple(secondary_pairs)


def _single_author_display_pairs_uncached(
    raw_value: object,
) -> tuple[tuple[str, str], ...]:
    primary_pairs, secondary_pairs = _classified_author_display_pairs_uncached(
        raw_value
    )
    return primary_pairs if primary_pairs else secondary_pairs


@lru_cache(maxsize=4096)
def _cached_single_author_display_pairs(
    value: str,
) -> tuple[tuple[tuple[str, str], ...], tuple[tuple[str, str], ...]]:
    return _classified_author_display_pairs_uncached(value)


def book_author_display_map(
    *values: object,
    include_secondary: bool = False,
) -> dict[str, str]:
    """Map normalized contributor keys to clean human-readable contributor names."""

    primary_labels: dict[str, str] = {}
    secondary_labels: dict[str, str] = {}
    for raw_value in values:
        if raw_value is None or raw_value == "":
            continue
        primary_pairs, secondary_pairs = (
            _cached_single_author_display_pairs(raw_value)
            if type(raw_value) is str and len(raw_value) <= 512
            else _classified_author_display_pairs_uncached(raw_value)
        )
        for key, label in primary_pairs:
            primary_labels.setdefault(key, label)
        for key, label in secondary_pairs:
            secondary_labels.setdefault(key, label)
    if include_secondary and primary_labels:
        merged = dict(primary_labels)
        for key, label in secondary_labels.items():
            merged.setdefault(key, label)
        return merged
    return primary_labels if primary_labels else secondary_labels


def book_row_author_display_map(item) -> dict[str, str]:
    """Return normalized contributor key -> clean display name for a book row."""

    return book_author_display_map(
        _row_value(item, "author"),
        _row_value(item, "additional_authors"),
    )


def book_row_author_identity_keys_readonly(item) -> frozenset[str] | set[str]:
    """Return read-only normalized contributor keys for a book row from the bounded cache."""

    return _author_identity_keys_readonly(
        _row_value(item, "author"),
        _row_value(item, "additional_authors"),
    )


def book_row_author_identity_keys(item) -> set[str]:
    """Return normalized contributor keys for a read, shelf, or candidate row.

    ``reads`` and ``goodreads_shelf_items`` store a separate
    ``additional_authors`` column populated by Goodreads CSV imports (with no
    historical backfill prior to CSV re-import), whereas ``candidates`` only
    stores ``author``. Secondary-author matching via ``additional_authors`` is
    therefore asymmetric unless co-authors also appear inline in
    ``candidates.author`` or the rows match by ISBN or verified work ID.
    """

    return set(book_row_author_identity_keys_readonly(item))


@lru_cache(maxsize=4096)
def _cached_folded_author_match_key(value: str) -> str:
    return _uncached_folded_author_match_key(value)


def _uncached_folded_author_match_key(value: object) -> str:
    tokens = fold_latin_part(value).split()
    initials: list[str] = []
    while tokens and len(tokens[0]) == 1:
        initials.append(tokens.pop(0))
    if initials:
        tokens.insert(0, "".join(initials))
    while len(tokens) >= 2 and tokens[-2:] == ["et", "al"]:
        tokens = tokens[:-2]
    while tokens and tokens[-1] in _AUTHOR_SUFFIXES:
        tokens.pop()
    return " ".join(tokens)


def _folded_author_match_key(value: object) -> str:
    """Return a Latin-folded author match key collapsing initials and suffixes."""

    text = str(value or "")
    if len(text) <= 512:
        return _cached_folded_author_match_key(text)
    return _uncached_folded_author_match_key(text)


def _split_contributor_segments(raw_text: str) -> tuple[list[str], bool]:
    masked = (
        _BRACKETED_TAG.sub(lambda match: "x" * len(match.group(0)), raw_text)
        if ("(" in raw_text or "[" in raw_text)
        else raw_text
    )
    segments: list[str] = []
    has_explicit_coauthor_sep = False
    last_end = 0
    for match in _AUTHOR_SEPARATOR.finditer(masked):
        piece = raw_text[last_end : match.start()].strip()
        if piece:
            segments.append(piece)
        if not has_explicit_coauthor_sep and _COAUTHOR_EXPLICIT_SEPARATOR.search(
            match.group(0)
        ):
            has_explicit_coauthor_sep = True
        last_end = match.end()
    tail = raw_text[last_end:].strip()
    if tail:
        segments.append(tail)
    return segments, has_explicit_coauthor_sep


def _is_excluded_contributor_segment(segment: str) -> bool:
    if "(" in segment or "[" in segment:
        has_secondary_tag = False
        has_primary_tag = False
        for match in _BRACKETED_TAG.finditer(segment):
            tag_body = (match.group(1) or match.group(2) or "").strip()
            if not tag_body:
                continue
            role_kind = _classify_role_paren(tag_body)
            if role_kind == "primary":
                has_primary_tag = True
            elif role_kind == "secondary":
                has_secondary_tag = True
        if has_secondary_tag and not has_primary_tag:
            return True
    if not _EXCLUDED_ROLE_HINT.search(segment):
        return False
    stripped = _AUTHOR_TAG_NOTE.sub("", segment).strip()
    if not stripped:
        return False
    return bool(
        _LEADING_CREDIT_ROLE.search(stripped)
        or _TRAILING_CREDIT_ROLE.search(stripped)
    )


def _strip_contributor_author_tags(segment: str) -> str:
    cleaned = _AUTHOR_TAG_NOTE.sub("", segment)
    cleaned = _AUTHOR_ROLE_NOTE.sub("", cleaned)
    return cleaned.strip()


def _folded_author_identity_keys_uncached(*values: object) -> set[str]:
    keys: set[str] = set()
    secondary_fallback_keys: set[str] = set()
    for raw_value in values:
        text = unicodedata.normalize("NFKC", str(raw_value or "")).strip()
        if not text:
            continue
        raw_segments, has_explicit_coauthor_sep = _split_contributor_segments(text)
        if not raw_segments:
            continue
        cleaned_segments: list[str] = []
        cleaned_has_role: list[bool] = []
        secondary_fallback_segments: list[str] = []
        for segment in raw_segments:
            role_normalized = (
                _BRACKETED_TAG.sub(
                    lambda match: f"({match.group(1) or match.group(2)})",
                    segment,
                )
                if "[" in segment
                else segment
            )
            cleaned_role, is_secondary, saw_role = _strip_and_classify_contributor_roles(
                role_normalized
            )
            if is_secondary:
                if cleaned_role:
                    secondary_fallback_segments.append(cleaned_role)
                continue
            if _is_excluded_contributor_segment(segment):
                cleaned_credit = _LEADING_CREDIT_ROLE.sub(
                    "", cleaned_role or segment
                ).strip()
                cleaned_credit = _TRAILING_CREDIT_ROLE.sub("", cleaned_credit).strip()
                if cleaned_credit:
                    secondary_fallback_segments.append(cleaned_credit)
                continue
            cleaned = (
                _strip_contributor_author_tags(cleaned_role)
                if ("(" in cleaned_role or "[" in cleaned_role)
                else cleaned_role
            )
            if cleaned:
                cleaned_segments.append(cleaned)
                cleaned_has_role.append(saw_role)
        if not cleaned_segments:
            fallback_keys = {
                key
                for segment in secondary_fallback_segments
                if (key := _folded_author_match_key(segment))
                and key not in _NON_AUTHOR_KEYS
            }
            secondary_fallback_keys.update(fallback_keys)
            continue
        normalized_entries = [
            (segment, key, has_role)
            for segment, has_role in zip(cleaned_segments, cleaned_has_role)
            if (key := _folded_author_match_key(segment)) and key not in _NON_AUTHOR_KEYS
        ]
        if not normalized_entries:
            continue
        if len(normalized_entries) == 1:
            keys.add(normalized_entries[0][1])
            continue
        normalized_segments = [key for _, key, _ in normalized_entries]
        is_inverted_author = (
            not has_explicit_coauthor_sep
            and len(normalized_segments) == 2
            and _looks_like_inverted_author_pair(
                normalized_segments[0],
                normalized_entries[0][2],
                normalized_segments[1],
            )
        )
        full_contributors = [
            key for key in normalized_segments if len(key.split()) >= 2
        ]
        if (full_contributors or has_explicit_coauthor_sep) and not is_inverted_author:
            substantive = [key for key in normalized_segments if len(key) >= 2]
            if substantive:
                keys.update(substantive)
                continue
        fallback = _folded_author_match_key(
            f"{normalized_entries[1][0]} {normalized_entries[0][0]}"
            if is_inverted_author
            else " ".join(cleaned_segments)
        )
        if fallback and fallback not in _NON_AUTHOR_KEYS:
            keys.add(fallback)
    if not keys:
        keys.update(secondary_fallback_keys)
    return keys


@lru_cache(maxsize=4096)
def _cached_folded_author_identity_keys(values: tuple[str, ...]) -> frozenset[str]:
    return frozenset(_folded_author_identity_keys_uncached(*values))


def _folded_author_identity_keys_readonly(*values: object) -> frozenset[str] | set[str]:
    if len(values) <= 4 and all(
        value is None or (type(value) is str and len(value) <= 512)
        for value in values
    ):
        normalized = tuple("" if value is None else value for value in values)
        return _cached_folded_author_identity_keys(normalized)
    return _folded_author_identity_keys_uncached(*values)


@lru_cache(maxsize=4096)
def _ascii_contributor_needs_mononym_or_role_override(
    author: str, additional_authors: str
) -> bool:
    for raw in (author, additional_authors):
        if not raw:
            continue
        if _EXCLUDED_ROLE_HINT.search(raw) or "[" in raw:
            return True
        if _AUTHOR_SEPARATOR.search(raw):
            segments = [part.strip() for part in _AUTHOR_SEPARATOR.split(raw) if part.strip()]
            if len(segments) >= 2:
                norm = [
                    key
                    for seg in segments
                    if (key := _author_match_key(_AUTHOR_ROLE_NOTE.sub("", seg).strip()))
                    and key not in _NON_AUTHOR_KEYS
                ]
                if len(norm) >= 2:
                    has_single = any(len(k.split()) == 1 for k in norm)
                    has_multi = any(len(k.split()) >= 2 for k in norm)
                    if has_single and (has_multi or bool(_COAUTHOR_EXPLICIT_SEPARATOR.search(raw))):
                        return True
    return False


def book_row_slate_author_keys_readonly(item) -> frozenset[str] | set[str]:
    """Return Latin-folded, mononym-safe, role-filtered contributor keys for a row.

    Pure-ASCII rows without non-author role tags or co-credited mononyms delegate
    directly to ``book_row_author_identity_keys_readonly`` so serving stages share
    its bounded contributor cache.
    """

    author = _row_value(item, "author")
    additional_authors = _row_value(item, "additional_authors")
    a_str = "" if author is None else author if type(author) is str else str(author)
    b_str = (
        ""
        if additional_authors is None
        else additional_authors
        if type(additional_authors) is str
        else str(additional_authors)
    )
    if (
        len(a_str) <= 512
        and len(b_str) <= 512
        and a_str.isascii()
        and b_str.isascii()
        and not _ascii_contributor_needs_mononym_or_role_override(a_str, b_str)
    ):
        if (author is None or type(author) is str) and (
            additional_authors is None or type(additional_authors) is str
        ):
            return _cached_book_author_identity_keys((a_str, b_str))
        return book_row_author_identity_keys_readonly(item)
    return _folded_author_identity_keys_readonly(author, additional_authors)


def _is_explicit_genre_or_edition_subtitle(subtitle: str) -> bool:
    raw = subtitle.strip()
    if not raw or _TITLE_SEPARATOR.search(raw):
        return False
    if _NUMBERED_SERIES_SUBTITLE.match(raw):
        return False
    sub = canonical_part(raw)
    if not sub:
        return False
    if _COLLECTION_OR_OMNIBUS_SUBTITLE.search(sub):
        return False
    if _EXPLICIT_EDITION_SUBTITLE.match(sub):
        return True
    if _PLURAL_COLLECTION_SUBTITLE.match(sub):
        return False
    return bool(_EXPLICIT_GENRE_SUBTITLE.match(sub))


def _expand_title_aliases(keys: set[str]) -> set[str]:
    expanded = set(keys)
    for key in list(keys):
        expanded.update(_TITLE_ALIASES.get(key, ()))
        words = key.split()
        if len(words) >= 4 and words[0] in {"a", "an", "the"}:
            expanded.add(" ".join(words[1:]))
    return expanded


def _split_title_match_keys_uncached(value: object) -> tuple[set[str], set[str]]:
    """Return ``(exact_keys, prefix_keys)`` for a book title.

    ``exact_keys`` cover the full title after format/series normalization plus
    explicit genre or edition subtitle variants (e.g. ``Piranesi: A Novel``,
    ``Dune: Deluxe Edition``). ``prefix_keys`` hold heuristic article-led
    omitted-subtitle prefixes on longer or distinctive titles so a bare title
    matches its subtitled edition without allowing two distinct subtitle
    sequels (e.g. ``The Dark Tower: The Gunslinger`` and ``The Dark Tower: The
    Drawing of the Three``) to match each other via a shared prefix.
    """

    title = _title_without_format_suffix(value)
    if not title:
        return set(), set()
    exact_raw: set[str] = set()
    prefix_raw: set[str] = set()
    variants = [title]

    current = title
    while current:
        paren_match = _TRAILING_PAREN.match(current)
        if paren_match and _is_explicit_genre_or_edition_subtitle(paren_match.group(2)):
            stripped = _title_without_format_suffix(paren_match.group(1))
            if stripped and stripped != current:
                variants.append(stripped)
                current = stripped
                continue
        right_match = _RIGHT_TITLE_SEPARATOR.match(current)
        if right_match and _is_explicit_genre_or_edition_subtitle(right_match.group(2)):
            stripped = _title_without_format_suffix(right_match.group(1))
            if stripped and stripped != current:
                variants.append(stripped)
                current = stripped
                continue
        break

    series_info = extract_series_info(value)
    if series_info.volume and series_info.base_matches_series:
        base_canon = canonical_part(_title_without_format_suffix(series_info.base_title))
        if base_canon:
            exact_raw.add(canonical_part(f"{base_canon} volume {series_info.volume}"))
            if series_info.volume == "1":
                exact_raw.add(base_canon)

    for variant in variants:
        normalized = canonical_part(variant)
        if normalized:
            exact_raw.add(normalized)
        variant_series = extract_series_info(variant)
        parts = _TITLE_SEPARATOR.split(variant, maxsplit=1)
        if len(parts) == 2:
            prefix = canonical_part(_title_without_format_suffix(parts[0]))
            subtitle = parts[1].strip()
            if not prefix:
                continue
            prefix_series = extract_series_info(parts[0])
            has_unstripped_sequel_marker = bool(
                variant_series.volume
                and variant_series.volume != "1"
                and prefix_series.volume != variant_series.volume
            )
            if has_unstripped_sequel_marker:
                continue
            if _is_explicit_genre_or_edition_subtitle(subtitle):
                exact_raw.add(prefix)
                continue
            words = prefix.split()
            distinctive_two_word_title = (
                len(words) == 2 and any(len(word) >= 9 for word in words)
            )
            canonical_subtitle = canonical_part(subtitle)
            subtitle_words = canonical_subtitle.split()
            is_series_or_collection_subtitle = (
                bool(_NUMBERED_SERIES_SUBTITLE.match(subtitle))
                or bool(_PLURAL_COLLECTION_SUBTITLE.match(subtitle))
                or bool(_COLLECTION_OR_OMNIBUS_SUBTITLE.search(canonical_subtitle))
            )
            article_led_subtitle = (
                bool(_ARTICLE_LED_SUBTITLE.match(subtitle))
                and not is_series_or_collection_subtitle
            )
            long_descriptive_subtitle = (
                not is_series_or_collection_subtitle
                and (
                    ((len(words) >= 3 or distinctive_two_word_title) and len(subtitle_words) >= 5)
                    or (len(words) == 2 and len(subtitle_words) >= 6)
                )
            )
            if (
                article_led_subtitle and (len(words) >= 3 or distinctive_two_word_title)
            ) or long_descriptive_subtitle:
                prefix_raw.add(prefix)

    exact_keys = _expand_title_aliases(exact_raw)
    prefix_keys = _expand_title_aliases(prefix_raw) - exact_keys
    return exact_keys, prefix_keys


@lru_cache(maxsize=2048)
def _cached_split_title_match_keys(value: str) -> tuple[frozenset[str], frozenset[str]]:
    exact_keys, prefix_keys = _split_title_match_keys_uncached(value)
    return frozenset(exact_keys), frozenset(prefix_keys)


def _split_title_keys_readonly(
    value: object,
) -> tuple[frozenset[str] | set[str], frozenset[str] | set[str]]:
    if type(value) is str and len(value) <= 512:
        return _cached_split_title_match_keys(value)
    return _split_title_match_keys_uncached(value)


@lru_cache(maxsize=2048)
def _cached_folded_split_title_match_keys(
    value: str,
) -> tuple[frozenset[str], frozenset[str]]:
    folded_syntax = _fold_latin_syntax(value)
    exact_keys, prefix_keys = _split_title_match_keys_uncached(folded_syntax)
    folded_exact = {fold_latin_part(key) for key in exact_keys if key}
    folded_prefix = {fold_latin_part(key) for key in prefix_keys if key} - folded_exact
    return frozenset(folded_exact), frozenset(folded_prefix)


def _folded_split_title_keys_readonly(
    value: object,
) -> tuple[frozenset[str] | set[str], frozenset[str] | set[str]]:
    if type(value) is str and len(value) <= 512:
        if value.isascii():
            return _cached_split_title_match_keys(value)
        return _cached_folded_split_title_match_keys(value)
    text = str(value or "")
    if text.isascii():
        return _split_title_match_keys_uncached(text)
    folded_syntax = _fold_latin_syntax(text)
    exact_keys, prefix_keys = _split_title_match_keys_uncached(folded_syntax)
    folded_exact = {fold_latin_part(key) for key in exact_keys if key}
    folded_prefix = {fold_latin_part(key) for key in prefix_keys if key} - folded_exact
    return folded_exact, folded_prefix


def folded_catalog_title_identity_key(value: object) -> str:
    """Return a Latin-folded full catalog title key after format-suffix cleanup."""

    text = str(value or "")
    if not text:
        return ""
    if text.isascii():
        return book_catalog_title_identity_key(text)
    return fold_latin_part(book_catalog_title_identity_key(_fold_latin_syntax(text)))


def folded_title_matches(left: object, right: object) -> bool:
    """Return whether two titles match using Latin-folded exact/prefix keys.

    Matches exact keys to exact keys and exact keys to omitted-subtitle prefix
    keys, but never prefix keys to prefix keys so distinct subtitled sequels
    remain separate.
    """

    left_exact, left_prefix = _folded_split_title_keys_readonly(left)
    if not left_exact and not left_prefix:
        return False
    right_exact, right_prefix = _folded_split_title_keys_readonly(right)
    if not right_exact and not right_prefix:
        return False
    return bool(
        (left_exact & right_exact)
        or (left_exact & right_prefix)
        or (left_prefix & right_exact)
    )


def _coerce_author_match_values(value: object) -> tuple[object, ...]:
    if value is None:
        return ()
    if isinstance(value, (str, bytes)):
        return (value,)
    if isinstance(value, Mapping):
        return ()
    if isinstance(value, Iterable):
        return tuple(item for item in value if item)
    return (value,)


def folded_author_matches(left: object, right: object) -> bool:
    """Return whether two author specifications match using folded identity keys.

    Folds Latin diacritics, strips contributor role tags, prioritizes primary
    authors over secondary roles, and supports folded first-initial plus
    surname fallback while rejecting surname-only and conflicting given-name
    matches.
    """

    left_values = _coerce_author_match_values(left)
    if not left_values:
        return False
    right_values = _coerce_author_match_values(right)
    if not right_values:
        return False
    left_keys = _folded_author_identity_keys_readonly(*left_values)
    if not left_keys:
        return False
    right_keys = _folded_author_identity_keys_readonly(*right_values)
    if not right_keys:
        return False
    if left_keys & right_keys:
        return True
    for left_key in left_keys:
        left_tokens = left_key.split()
        if len(left_tokens) < 2:
            continue
        for right_key in right_keys:
            right_tokens = right_key.split()
            if len(right_tokens) < 2:
                continue
            if (
                left_tokens[-1] == right_tokens[-1]
                and left_tokens[0][0] == right_tokens[0][0]
                and (
                    left_tokens[0] == right_tokens[0]
                    or len(left_tokens[0]) == 1
                    or len(right_tokens[0]) == 1
                )
            ):
                return True
    return False


def folded_author_cache_key(*values: object) -> tuple[str, ...]:
    """Return a hashable, role-stripped, Latin-folded author key for caching."""

    return tuple(sorted(_folded_author_identity_keys_readonly(*values)))


def clean_author_query(value: object) -> str:
    """Return an outbound query author string stripped of contributor role tags."""

    text = unicodedata.normalize("NFKC", str(value or "")).strip()
    if not text:
        return ""
    stripped = _AUTHOR_TAG_NOTE.sub("", text).strip()
    if not stripped:
        return ""
    display_map = book_author_display_map(stripped)
    if display_map:
        return ", ".join(display_map.values())
    return ""


def _split_title_match_keys(value: object) -> tuple[set[str], set[str]]:
    """Return fresh exact/prefix sets, reusing work for common short strings."""

    if type(value) is str and len(value) <= 512:
        exact_keys, prefix_keys = _cached_split_title_match_keys(value)
        return set(exact_keys), set(prefix_keys)
    return _split_title_match_keys_uncached(value)


def _quality_isbn_usable(item) -> bool:
    """Whether ``quality_isbn13`` / ``quality_isbn10`` may participate in dedupe.

    Rows audited under ``candidate-quality-v6`` or later explicitly record
    ``isbn_verified = 1`` for source/ISBN-query matches and ``0`` for
    unverified title-search work bags. Pre-v6 non-pending rows keep their
    catalog ISBN keys until background re-audit stamps them at v6+ so
    read-overlap detection never regresses immediately after migration.
    """

    verified_flag = _row_value(item, "quality_isbn_verified", None)
    if verified_flag is None:
        verified_flag = _row_value(item, "isbn_verified", None)
    if verified_flag is None:
        return True
    if bool(verified_flag):
        return True
    quality_status = str(_row_value(item, "quality_status") or "").strip().lower()
    if quality_status == "pending":
        return False
    audit_version = str(
        _row_value(item, "quality_audit_version")
        or _row_value(item, "audit_version")
        or ""
    ).strip()
    if not audit_version:
        return False
    version_match = _QUALITY_VERSION_NUMBER.fullmatch(audit_version)
    if version_match and int(version_match.group(1)) >= _ISBN_VERIFIED_MIN_QUALITY_VERSION:
        return False
    return True


def raw_isbn_disqualified(item) -> bool:
    """Return True when quality flags disqualify raw catalog ISBNs for matching."""

    raw_flags = _row_value(item, "flags_json", None)
    if raw_flags is None:
        raw_flags = _row_value(item, "quality_flags_json", None)
    if not raw_flags or raw_flags == "[]":
        return False
    if isinstance(raw_flags, str):
        if "identifier_mismatch" not in raw_flags and "corrupt_isbn" not in raw_flags:
            return False
        try:
            parsed = json.loads(raw_flags)
        except (TypeError, ValueError, json.JSONDecodeError):
            return False
        raw_flags = parsed
    if isinstance(raw_flags, (list, tuple, set, frozenset)):
        return any(
            str(flag or "").strip() in {"identifier_mismatch", "corrupt_isbn"}
            for flag in raw_flags
        )
    return False


_raw_isbn_disqualified = raw_isbn_disqualified


def _isbn_match_keys(item) -> set[tuple[str, str]]:
    """Return validated, edition-level identifiers for a catalog row."""

    keys: set[tuple[str, str]] = set()
    seen_scalars: set[str | int] = set()

    def _add_value(value: object) -> None:
        if isinstance(value, (list, tuple, set)):
            isbn13, _isbn10 = isbn_parts(value)
        elif isinstance(value, (str, int)):
            if value in seen_scalars:
                return
            seen_scalars.add(value)
            isbn13 = canonical_isbn(value)
        else:
            isbn13 = canonical_isbn(value)
        if isbn13:
            # canonical_isbn / isbn_parts maps a valid ISBN-10 to its ISBN-13
            # equivalent, so both representations share one key.
            keys.add(("isbn", isbn13))

    raw_isbn_values = [
        value
        for field in ("isbn", "isbn10", "isbn13")
        if (value := _row_value(item, field))
    ]
    if raw_isbn_values and not _raw_isbn_disqualified(item):
        for value in raw_isbn_values:
            _add_value(value)
    quality_values = (
        _row_value(item, "quality_isbn10"),
        _row_value(item, "quality_isbn13"),
    )
    if any(
        value and (not isinstance(value, (str, int)) or value not in seen_scalars)
        for value in quality_values
    ) and _quality_isbn_usable(item):
        for value in quality_values:
            if value:
                _add_value(value)
    return keys


def _extract_openlibrary_work_token(value: object, *, allow_bare: bool = False) -> str:
    raw = str(value or "").strip()
    if not raw or "ol" not in raw.lower():
        return ""
    target = urlparse(raw).path if raw.startswith(("http://", "https://")) else raw
    if _OPEN_LIBRARY_EDITION.search(target):
        return ""
    match = _OPEN_LIBRARY_WORK.search(target)
    if match:
        return match.group(1).upper()
    if allow_bare:
        bare = _OPEN_LIBRARY_BARE_WORK.fullmatch(target)
        if bare:
            return bare.group(1).upper()
    return ""


def _work_match_keys(item) -> set[tuple[str, str, str]]:
    """Return provider-scoped work IDs, ignoring editions and unscoped IDs.

    Work IDs only match when both rows identify the same catalog provider. An
    Open Library work URL is self-identifying; other IDs need an explicit
    provider so unrelated providers cannot collide on short opaque IDs.
    """

    keys: set[tuple[str, str, str]] = set()
    for field_name in (
        "openlibrary_work_id",
        "quality_openlibrary_work_id",
        "publication_work_id",
    ):
        token = _extract_openlibrary_work_token(_row_value(item, field_name), allow_bare=True)
        if token:
            keys.add(("work", "openlibrary", token))
    quality_provider = (
        str(_row_value(item, "quality_provider") or "")
        .strip()
        .casefold()
        .replace(" ", "_")
    )
    provider = str(
        quality_provider
        or _row_value(item, "work_id_provider")
        or _row_value(item, "provider")
        or ""
    ).strip().casefold().replace(" ", "_")

    has_explicit_work_id = False
    for field_name in ("quality_work_id", "work_id"):
        raw = str(_row_value(item, field_name) or "").strip()
        if not raw or _OPEN_LIBRARY_EDITION.search(raw):
            continue
        has_explicit_work_id = True
        token = _extract_openlibrary_work_token(raw, allow_bare=False)
        if token:
            keys.add(("work", "openlibrary", token))
            continue
        identifier = raw
        if raw.startswith(("http://", "https://")):
            parsed = urlparse(raw)
            identifier = parsed.path.rstrip("/") or parsed.netloc
        identifier = identifier.strip().rstrip("/")
        if not identifier or _OPEN_LIBRARY_EDITION.search(identifier):
            continue
        if provider == "openlibrary":
            bare = _OPEN_LIBRARY_BARE_WORK.fullmatch(identifier)
            if bare:
                keys.add(("work", "openlibrary", bare.group(1).upper()))
            else:
                keys.add(("work", "openlibrary", identifier))
            continue
        if provider:
            keys.add(("work", provider, identifier))

    if not has_explicit_work_id and quality_provider == "apple_books":
        raw_apple_id = str(_row_value(item, "quality_provider_id") or "").strip()
        if raw_apple_id and not _OPEN_LIBRARY_EDITION.search(raw_apple_id):
            identifier = raw_apple_id
            if raw_apple_id.startswith(("http://", "https://")):
                parsed = urlparse(raw_apple_id)
                identifier = parsed.path.rstrip("/") or parsed.netloc
            identifier = identifier.strip().rstrip("/")
            if identifier and not _OPEN_LIBRARY_EDITION.search(identifier):
                keys.add(("work", "apple_books", identifier))

    source_token = _extract_openlibrary_work_token(
        _row_value(item, "source_url"), allow_bare=False
    )
    if source_token:
        keys.add(("work", "openlibrary", source_token))

    return keys


def _author_identity_state(
    author: object,
    additional_authors: object = "",
) -> tuple[frozenset[str] | set[str], str | None]:
    author_keys = _author_identity_keys_readonly(author, additional_authors)
    if author_keys:
        return author_keys, None
    raw_primary = canonical_part(author)
    raw_secondary = canonical_part(additional_authors)
    if raw_primary in {"", "unknown author"} and not raw_secondary:
        return frozenset(), raw_primary
    return frozenset(), None


def _folded_author_identity_state(
    author: object,
    additional_authors: object = "",
) -> tuple[frozenset[str] | set[str], str | None]:
    author_keys = _folded_author_identity_keys_readonly(author, additional_authors)
    if author_keys:
        return author_keys, None
    raw_primary = fold_latin_part(author)
    raw_secondary = fold_latin_part(additional_authors)
    if raw_primary in {"", "unknown author"} and not raw_secondary:
        return frozenset(), raw_primary
    return frozenset(), None


@lru_cache(maxsize=4096)
def _cached_event_work_match_keys(
    title: str,
    author: str,
    additional_authors: str,
) -> tuple[frozenset[tuple[str, ...]], frozenset[tuple[str, ...]]]:
    exact_titles, prefix_titles = _folded_split_title_keys_readonly(title)
    author_keys, unknown_author_key = _folded_author_identity_state(
        author, additional_authors
    )
    if not exact_titles and not prefix_titles:
        if author_keys:
            return (
                frozenset((author_key, "") for author_key in sorted(author_keys)),
                frozenset(),
            )
        return frozenset(), frozenset()
    exact_keys = _author_title_keys_from_state(
        exact_titles,
        author_keys,
        unknown_author_key,
        include_individual_contributors=True,
    )
    prefix_keys = (
        _author_title_keys_from_state(
            prefix_titles,
            author_keys,
            unknown_author_key,
            include_individual_contributors=False,
        )
        - exact_keys
    )
    return frozenset(exact_keys), frozenset(prefix_keys)


def book_event_work_match_keys_readonly(
    title: object,
    author: object,
    additional_authors: object = "",
) -> tuple[frozenset[tuple[str, ...]] | set[tuple[str, ...]], frozenset[tuple[str, ...]] | set[tuple[str, ...]]]:
    """Return cached two-tier folded work keys for interaction event grouping."""

    t_str = "" if title is None else title if type(title) is str else str(title)
    a_str = "" if author is None else author if type(author) is str else str(author)
    b_str = (
        ""
        if additional_authors is None
        else additional_authors
        if type(additional_authors) is str
        else str(additional_authors)
    )
    if len(t_str) <= 512 and len(a_str) <= 512 and len(b_str) <= 512:
        return _cached_event_work_match_keys(t_str, a_str, b_str)
    exact_titles, prefix_titles = _folded_split_title_keys_readonly(t_str)
    author_keys, unknown_author_key = _folded_author_identity_state(a_str, b_str)
    if not exact_titles and not prefix_titles:
        if author_keys:
            return {(author_key, "") for author_key in author_keys}, set()
        return set(), set()
    exact_keys = _author_title_keys_from_state(
        exact_titles,
        author_keys,
        unknown_author_key,
        include_individual_contributors=True,
    )
    prefix_keys = (
        _author_title_keys_from_state(
            prefix_titles,
            author_keys,
            unknown_author_key,
            include_individual_contributors=False,
        )
        - exact_keys
    )
    return exact_keys, prefix_keys


def _author_title_keys_from_state(
    title_keys: frozenset[str] | set[str],
    author_keys: frozenset[str] | set[str],
    unknown_author_key: str | None,
    *,
    include_individual_contributors: bool = True,
) -> set[tuple[str, str]]:
    if not title_keys:
        return set()
    if author_keys:
        full_author_key = f"set:{'&'.join(sorted(author_keys))}"
        if include_individual_contributors:
            return {
                (author_key, title_key)
                for author_key in (*author_keys, full_author_key)
                for title_key in title_keys
            }
        return {(full_author_key, title_key) for title_key in title_keys}
    if unknown_author_key is not None:
        return {(unknown_author_key, title_key) for title_key in title_keys}
    return set()


def _author_title_keys_for_row(
    title_keys: set[str],
    author: object,
    additional_authors: object = "",
    *,
    include_individual_contributors: bool = True,
) -> set[tuple[str, str]]:
    if not title_keys:
        return set()
    author_keys, unknown_author_key = _author_identity_state(
        author, additional_authors
    )
    return _author_title_keys_from_state(
        title_keys,
        author_keys,
        unknown_author_key,
        include_individual_contributors=include_individual_contributors,
    )


_WORKER_IDENTITY_COUNTER = itertools.count(1)
_MAIN_THREAD_ID = threading.main_thread().ident


def _maybe_yield_worker_thread() -> None:
    if (
        (next(_WORKER_IDENTITY_COUNTER) & 63) == 0
        and threading.get_ident() != _MAIN_THREAD_ID
    ):
        time.sleep(0.0002)


def _resolved_author_identity_state(
    author: object,
    additional_authors: object = "",
) -> tuple[frozenset[str] | set[str], str | None]:
    needs_folded, _ = _row_needs_folded_read_identity("", author, additional_authors)
    if not needs_folded:
        return _author_identity_state(author, additional_authors)
    return _folded_author_identity_state(author, additional_authors)


def _resolved_title_and_author_identity_state(
    title: object,
    author: object,
    additional_authors: object = "",
) -> tuple[
    frozenset[str] | set[str],
    frozenset[str] | set[str],
    frozenset[str] | set[str],
    str | None,
]:
    t_str = "" if title is None else title if type(title) is str else str(title)
    if t_str.isascii():
        exact_titles, prefix_titles = _split_title_keys_readonly(title)
    else:
        exact_titles, prefix_titles = _folded_split_title_keys_readonly(title)
    author_keys, unknown_author_key = _resolved_author_identity_state(
        author, additional_authors
    )
    return exact_titles, prefix_titles, author_keys, unknown_author_key


def _parse_row_identity(
    item,
) -> tuple[
    set[tuple[str, ...]],
    set[tuple[str, ...]],
    frozenset[str] | set[str],
    frozenset[str] | set[str],
    frozenset[str] | set[str],
    str | None,
]:
    _maybe_yield_worker_thread()
    title = _row_value(item, "title")
    author = _row_value(item, "author")
    additional_authors = _row_value(item, "additional_authors")
    exact_titles, prefix_titles, author_keys, unknown_author_key = (
        _resolved_title_and_author_identity_state(title, author, additional_authors)
    )
    exact_keys: set[tuple[str, ...]] = _author_title_keys_from_state(
        exact_titles,
        author_keys,
        unknown_author_key,
        include_individual_contributors=True,
    )
    exact_keys.update(_isbn_match_keys(item))
    exact_keys.update(_work_match_keys(item))
    prefix_keys: set[tuple[str, ...]] = (
        _author_title_keys_from_state(
            prefix_titles,
            author_keys,
            unknown_author_key,
            include_individual_contributors=False,
        )
        - exact_keys
    )
    return (
        exact_keys,
        prefix_keys,
        exact_titles,
        prefix_titles,
        author_keys,
        unknown_author_key,
    )


def book_row_exact_and_prefix_match_keys(
    item,
) -> tuple[set[tuple[str, ...]], set[tuple[str, ...]]]:
    """Return ``(exact_keys, prefix_keys)`` for a read, shelf, or candidate row.

    ``exact_keys`` include exact/genre-edition title variants (paired with both
    individual contributors and the full contributor set), validated ISBNs, and
    provider-scoped work IDs. ``prefix_keys`` hold heuristic omitted-subtitle
    prefixes paired only with the full normalized contributor set so bare titles
    match subtitled editions without matching two distinct subtitle sequels or
    partial co-author adaptations against each other.
    """

    exact_keys, prefix_keys, _, _, _, _ = _parse_row_identity(item)
    return exact_keys, prefix_keys


@dataclass(slots=True)
class WorkIdentityIndex:
    """Two-tier work identity index separating exact keys from prefix keys.

    Exact keys match both exact keys and omitted-subtitle prefix keys, while two
    prefix keys never match each other. This matches a bare title to a subtitled
    edition by the same author while keeping distinct sequels separate.
    """

    exact_keys: set[tuple[str, ...]] = field(default_factory=set)
    prefix_keys: set[tuple[str, ...]] = field(default_factory=set)

    @classmethod
    def from_items(cls, items) -> "WorkIdentityIndex":
        index = cls()
        for item in items:
            index.add(item)
        return index

    def copy(self) -> "WorkIdentityIndex":
        return WorkIdentityIndex(
            exact_keys=set(self.exact_keys),
            prefix_keys=set(self.prefix_keys),
        )

    def add(self, item) -> None:
        exact, prefix = book_row_exact_and_prefix_match_keys(item)
        self.add_keys(exact, prefix)

    def add_keys(
        self,
        exact_keys: Iterable[tuple[str, ...]],
        prefix_keys: Iterable[tuple[str, ...]] = (),
    ) -> None:
        self.exact_keys.update(exact_keys)
        for key in prefix_keys:
            if key not in self.exact_keys:
                self.prefix_keys.add(key)
        if exact_keys and self.prefix_keys:
            self.prefix_keys.difference_update(self.exact_keys)

    def update(self, other) -> None:
        if isinstance(other, WorkIdentityIndex):
            self.add_keys(other.exact_keys, other.prefix_keys)
            return
        self.add_keys(other)

    def matches_keys(
        self,
        exact_keys: set[tuple[str, ...]] | frozenset[tuple[str, ...]],
        prefix_keys: set[tuple[str, ...]] | frozenset[tuple[str, ...]] = frozenset(),
    ) -> bool:
        return bool(
            (exact_keys & self.exact_keys)
            or (exact_keys & self.prefix_keys)
            or (prefix_keys & self.exact_keys)
        )

    def matches_index(self, other: "WorkIdentityIndex") -> bool:
        return self.matches_keys(other.exact_keys, other.prefix_keys)

    def matches(
        self,
        item,
        *,
        candidate_keys: "tuple[set[tuple[str, ...]], set[tuple[str, ...]]] | WorkIdentityIndex | None" = None,
    ) -> bool:
        if candidate_keys is not None:
            if isinstance(candidate_keys, WorkIdentityIndex):
                return self.matches_index(candidate_keys)
            exact, prefix = candidate_keys
            return self.matches_keys(exact, prefix)
        if isinstance(item, WorkIdentityIndex):
            return self.matches_index(item)
        exact, prefix = book_row_exact_and_prefix_match_keys(item)
        return self.matches_keys(exact, prefix)

    def covers(self, item) -> bool:
        if isinstance(item, WorkIdentityIndex):
            exact, prefix = item.exact_keys, item.prefix_keys
        else:
            exact, prefix = book_row_exact_and_prefix_match_keys(item)
        return exact.issubset(self.exact_keys) and prefix.issubset(
            self.prefix_keys | self.exact_keys
        )

    def __and__(self, other) -> set[tuple[str, ...]]:
        if isinstance(other, WorkIdentityIndex):
            return (
                (self.exact_keys & other.exact_keys)
                | (self.exact_keys & other.prefix_keys)
                | (self.prefix_keys & other.exact_keys)
            )
        if isinstance(other, (set, frozenset)):
            return (self.exact_keys | self.prefix_keys) & other
        return NotImplemented

    def __rand__(self, other) -> set[tuple[str, ...]]:
        if isinstance(other, (set, frozenset)):
            return other & (self.exact_keys | self.prefix_keys)
        return NotImplemented

    def __or__(self, other) -> "WorkIdentityIndex":
        if isinstance(other, WorkIdentityIndex):
            merged = self.copy()
            merged.update(other)
            return merged
        if isinstance(other, (set, frozenset)):
            merged = self.copy()
            merged.add_keys(other)
            return merged
        return NotImplemented

    def __ior__(self, other) -> "WorkIdentityIndex":
        self.update(other)
        return self

    def __bool__(self) -> bool:
        return bool(self.exact_keys or self.prefix_keys)

    def __len__(self) -> int:
        return len(self.exact_keys) + len(self.prefix_keys)

    def __iter__(self):
        yield from self.exact_keys
        yield from self.prefix_keys

    def __contains__(self, key: object) -> bool:
        return key in self.exact_keys or key in self.prefix_keys


def book_row_identity_match_keys(item) -> WorkIdentityIndex:
    """Return two-tier exact and prefix identity keys for a read, shelf, or candidate row."""

    exact_keys, prefix_keys = book_row_exact_and_prefix_match_keys(item)
    return WorkIdentityIndex(exact_keys=exact_keys, prefix_keys=prefix_keys)


def book_openlibrary_work_id(item) -> str:
    """Return a normalized Open Library work URL when the row has one."""

    for field_name in (
        "openlibrary_work_id",
        "quality_openlibrary_work_id",
        "publication_work_id",
    ):
        token = _extract_openlibrary_work_token(_row_value(item, field_name), allow_bare=True)
        if token:
            return f"/works/{token}"
    provider = str(
        _row_value(item, "quality_provider")
        or _row_value(item, "work_id_provider")
        or _row_value(item, "provider")
        or ""
    ).strip().casefold().replace(" ", "_")
    for field_name in ("quality_work_id", "work_id"):
        token = _extract_openlibrary_work_token(
            _row_value(item, field_name), allow_bare=(provider == "openlibrary")
        )
        if token:
            return f"/works/{token}"
    source_token = _extract_openlibrary_work_token(
        _row_value(item, "source_url"), allow_bare=False
    )
    if source_token:
        return f"/works/{source_token}"
    return ""


def read_metadata_identity_hash(read) -> str:
    """Fingerprint the read's bibliographic identity and verified work key."""

    isbn = _row_value(read, "isbn")
    isbn13, isbn10 = isbn_parts(isbn)
    identity = {
        "title": normalize_key(str(_row_value(read, "title") or ""), ""),
        "author": normalize_key("", str(_row_value(read, "author") or "")),
        "source_isbn": re.sub(r"[^0-9xX]", "", str(isbn or "")).upper(),
        "isbn13": isbn13,
        "isbn10": isbn10,
        "openlibrary_work_id": book_openlibrary_work_id(read),
    }
    encoded = json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def _is_unknown_author_row(item) -> bool:
    _, unknown_author_key = _resolved_author_identity_state(
        _row_value(item, "author"),
        _row_value(item, "additional_authors"),
    )
    return unknown_author_key is not None


def book_identity_match_keys(
    title: object,
    author: object,
    additional_authors: object = "",
) -> set[tuple[str, str]]:
    """Return indexed keys used by the conservative same-work matcher."""

    exact_titles, prefix_titles, author_keys, unknown_author_key = (
        _resolved_title_and_author_identity_state(title, author, additional_authors)
    )
    return _author_title_keys_from_state(
        exact_titles,
        author_keys,
        unknown_author_key,
        include_individual_contributors=True,
    ) | _author_title_keys_from_state(
        prefix_titles,
        author_keys,
        unknown_author_key,
        include_individual_contributors=False,
    )


def book_rows_match_asymmetrically(left, right) -> bool:
    """Return whether two rows match without prefix-to-prefix sequel collisions."""

    left_exact, left_prefix = book_row_exact_and_prefix_match_keys(left)
    right_exact, right_prefix = book_row_exact_and_prefix_match_keys(right)
    return bool(
        (left_exact & (right_exact | right_prefix))
        or (left_prefix & right_exact)
    )


@dataclass(frozen=True, slots=True)
class AsymmetricIdentityLookup:
    """Asymmetric identity index avoiding prefix-to-prefix sequel collisions.

    Indexed rows contribute ``exact_keys`` to both ``exact_match_keys`` and
    ``any_match_keys``, while ``prefix_keys`` enter ``any_match_keys`` only.
    Query rows match ``query_exact`` against ``any_match_keys`` and
    ``query_prefix`` against ``exact_match_keys``, preserving bare-to-subtitled
    edition matches in both directions while rejecting collisions between two
    distinct subtitled series volumes.
    """

    exact_match_keys: frozenset[tuple[str, ...]]
    any_match_keys: frozenset[tuple[str, ...]]
    rows_by_exact_key: dict[tuple[str, ...], tuple[object, ...]]
    rows_by_any_key: dict[tuple[str, ...], tuple[object, ...]]

    @classmethod
    def from_rows(cls, items) -> "AsymmetricIdentityLookup":
        exact_keys_set: set[tuple[str, ...]] = set()
        any_keys_set: set[tuple[str, ...]] = set()
        by_exact: dict[tuple[str, ...], list[object]] = {}
        by_any: dict[tuple[str, ...], list[object]] = {}
        in_worker = threading.current_thread() is not threading.main_thread()
        for idx, item in enumerate(items):
            if in_worker and idx and idx % 64 == 0:
                time.sleep(_WORKER_YIELD_SECONDS)
            item_exact, item_prefix = book_row_exact_and_prefix_match_keys(item)
            for key in item_exact:
                exact_keys_set.add(key)
                any_keys_set.add(key)
                by_exact.setdefault(key, []).append(item)
                by_any.setdefault(key, []).append(item)
            for key in item_prefix:
                any_keys_set.add(key)
                by_any.setdefault(key, []).append(item)
        return cls(
            exact_match_keys=frozenset(exact_keys_set),
            any_match_keys=frozenset(any_keys_set),
            rows_by_exact_key={key: tuple(rows) for key, rows in by_exact.items()},
            rows_by_any_key={key: tuple(rows) for key, rows in by_any.items()},
        )

    def __bool__(self) -> bool:
        return bool(self.any_match_keys)

    def matches_keys(
        self,
        query_exact: set[tuple[str, ...]] | frozenset[tuple[str, ...]],
        query_prefix: set[tuple[str, ...]] | frozenset[tuple[str, ...]] = frozenset(),
    ) -> bool:
        """Return whether precomputed ``(query_exact, query_prefix)`` match any indexed row."""

        if not self.any_match_keys:
            return False
        return bool(
            (query_exact & self.any_match_keys)
            or (query_prefix & self.exact_match_keys)
        )

    def matches(
        self,
        item,
        *,
        candidate_keys=None,
    ) -> bool:
        """Return whether ``item`` matches any indexed row asymmetrically."""

        if not self.any_match_keys:
            return False
        if candidate_keys is None:
            query_exact, query_prefix = book_row_exact_and_prefix_match_keys(item)
        elif hasattr(candidate_keys, "exact_keys") and hasattr(
            candidate_keys, "prefix_keys"
        ):
            query_exact = candidate_keys.exact_keys
            query_prefix = candidate_keys.prefix_keys
        else:
            query_exact, query_prefix = candidate_keys
        return self.matches_keys(query_exact, query_prefix)

    def matching_rows(
        self,
        item,
        *,
        candidate_keys: (
            tuple[set[tuple[str, ...]], set[tuple[str, ...]]]
            | WorkIdentityIndex
            | None
        ) = None,
    ) -> list[object]:
        """Return deduplicated indexed rows matching ``item`` in insertion order."""

        if not self.any_match_keys:
            return []
        query_exact, query_prefix = _unpack_candidate_keys(item, candidate_keys)
        seen_object_ids: set[int] = set()
        matched: list[object] = []
        for key in query_exact:
            for row in self.rows_by_any_key.get(key, ()):
                marker = id(row)
                if marker not in seen_object_ids:
                    seen_object_ids.add(marker)
                    matched.append(row)
        for key in query_prefix:
            for row in self.rows_by_exact_key.get(key, ()):
                marker = id(row)
                if marker not in seen_object_ids:
                    seen_object_ids.add(marker)
                    matched.append(row)
        return matched


def book_identity_match_index(items) -> WorkIdentityIndex:
    """Build a two-tier lookup index for a collection of bibliographic rows."""

    return WorkIdentityIndex.from_items(items)


@lru_cache(maxsize=4096)
def _cached_contributor_read_flags(
    author: str, additional_authors: str
) -> tuple[bool, bool]:
    has_role_override = bool(
        (author and ("[" in author or _EXCLUDED_ROLE_HINT.search(author)))
        or (
            additional_authors
            and (
                "[" in additional_authors
                or _EXCLUDED_ROLE_HINT.search(additional_authors)
            )
        )
    )
    if has_role_override:
        return True, True
    if not (author.isascii() and additional_authors.isascii()):
        return True, False
    if _ascii_contributor_needs_mononym_or_role_override(author, additional_authors):
        return True, False
    return False, False


def _row_needs_folded_read_identity(
    title: object,
    author: object,
    additional_authors: object,
) -> tuple[bool, bool]:
    t_str = "" if title is None else title if type(title) is str else str(title)
    a_str = "" if author is None else author if type(author) is str else str(author)
    b_str = (
        ""
        if additional_authors is None
        else additional_authors
        if type(additional_authors) is str
        else str(additional_authors)
    )
    if len(a_str) <= 512 and len(b_str) <= 512:
        needs_author_fold, has_role_override = _cached_contributor_read_flags(
            a_str, b_str
        )
        if has_role_override:
            return True, True
        if needs_author_fold or not t_str.isascii():
            return True, False
        return False, False
    has_role_override = bool(
        (a_str and (_EXCLUDED_ROLE_HINT.search(a_str) or "[" in a_str))
        or (b_str and (_EXCLUDED_ROLE_HINT.search(b_str) or "[" in b_str))
    )
    if has_role_override:
        return True, True
    if not (t_str.isascii() and a_str.isascii() and b_str.isascii()):
        return True, False
    if _AUTHOR_SEPARATOR.search(a_str) or _AUTHOR_SEPARATOR.search(b_str):
        return True, False
    return False, False


@dataclass(frozen=True, slots=True)
class ReadIdentityIndex:
    """Indexed read identities for filtering provider-discovered candidates.

    Known authors use Latin-folded title/author aliases, retained mononyms,
    role-filtered contributor segments, provider-scoped work IDs, and validated
    ISBN keys. Because ``reads`` stores a Goodreads CSV ``additional_authors``
    column while ``candidates`` stores only ``author``, secondary-author
    matching via ``additional_authors`` is read-side asymmetric unless
    co-authors also appear in ``candidates.author`` or the rows share an ISBN
    or verified work ID. A title-only fallback is retained when either side has
    no author or the exact ``Unknown author`` placeholder, where the available
    history or provider identity cannot support a safer comparison.
    """

    match_keys: frozenset[tuple[str, ...]]
    title_keys: frozenset[str]
    unknown_author_title_keys: frozenset[str]
    exact_match_keys: frozenset[tuple[str, ...]] = frozenset()
    exact_title_keys: frozenset[str] = frozenset()
    unknown_author_exact_title_keys: frozenset[str] = frozenset()
    read_author_keys: frozenset[str] = frozenset()
    read_countries: frozenset[str] = frozenset()
    _rows: tuple[object, ...] | None = field(default=None, repr=False, compare=False)
    _rows_by_match_key: dict[tuple[str, ...], tuple[int, ...]] | None = field(
        default=None, repr=False, compare=False
    )
    _rows_by_exact_match_key: dict[tuple[str, ...], tuple[int, ...]] | None = field(
        default=None, repr=False, compare=False
    )
    _rows_by_title_key: dict[str, tuple[int, ...]] | None = field(
        default=None, repr=False, compare=False
    )
    _rows_by_exact_title_key: dict[str, tuple[int, ...]] | None = field(
        default=None, repr=False, compare=False
    )
    _rows_by_unknown_author_title_key: dict[str, tuple[int, ...]] | None = field(
        default=None, repr=False, compare=False
    )
    _rows_by_unknown_author_exact_title_key: dict[str, tuple[int, ...]] | None = field(
        default=None, repr=False, compare=False
    )
    started_series: StartedSeriesIndex | None = field(
        default=None, repr=False, compare=False
    )

    @classmethod
    def from_reads(
        cls,
        reads,
        *,
        row_keys_out: list[tuple[set[tuple[str, ...]], set[tuple[str, ...]]]] | None = None,
        retain_rows: bool = False,
        allow_unknown_author_read_title_wildcards: bool = False,
    ) -> "ReadIdentityIndex":
        all_match_keys: set[tuple[str, ...]] = set()
        exact_match_keys: set[tuple[str, ...]] = set()
        all_title_keys: set[str] = set()
        exact_title_keys: set[str] = set()
        unknown_all_titles: set[str] = set()
        unknown_exact_titles: set[str] = set()
        read_author_keys: set[str] = set()
        read_countries: set[str] = set()
        retained_rows: list[object] | None = [] if retain_rows else None
        by_match_key: dict[tuple[str, ...], list[int]] | None = {} if retain_rows else None
        by_exact_match_key: dict[tuple[str, ...], list[int]] | None = (
            {} if retain_rows else None
        )
        by_title_key: dict[str, list[int]] | None = {} if retain_rows else None
        by_exact_title_key: dict[str, list[int]] | None = {} if retain_rows else None
        by_unknown_title_key: dict[str, list[int]] | None = {} if retain_rows else None
        by_unknown_exact_title_key: dict[str, list[int]] | None = (
            {} if retain_rows else None
        )
        in_worker = threading.current_thread() is not threading.main_thread()
        for idx, read in enumerate(reads):
            if in_worker and idx and idx % 64 == 0:
                time.sleep(_WORKER_YIELD_SECONDS)
            (
                read_exact,
                read_prefix,
                exact_titles,
                prefix_titles,
                author_keys,
                unknown_author_key,
            ) = _parse_row_identity(read)
            if row_keys_out is not None:
                row_keys_out.append((read_exact, read_prefix))

            exact_match_keys.update(read_exact)
            all_match_keys.update(read_exact)
            all_match_keys.update(read_prefix)
            exact_title_keys.update(exact_titles)
            all_title_keys.update(exact_titles)
            all_title_keys.update(prefix_titles)
            for author_key in author_keys:
                folded_author_key = _folded_author_match_key(author_key) or author_key
                if folded_author_key:
                    read_author_keys.add(folded_author_key)
            raw_country = (
                read.get("country")
                if isinstance(read, Mapping)
                else getattr(read, "country", None)
            )
            normalized_country = normalize_country(raw_country)
            if normalized_country:
                read_countries.add(normalized_country.casefold())
            if allow_unknown_author_read_title_wildcards and unknown_author_key is not None:
                unknown_exact_titles.update(exact_titles)
                unknown_all_titles.update(exact_titles)
                unknown_all_titles.update(prefix_titles)

            if retain_rows:
                assert retained_rows is not None
                assert by_match_key is not None
                assert by_exact_match_key is not None
                assert by_title_key is not None
                assert by_exact_title_key is not None
                assert by_unknown_title_key is not None
                assert by_unknown_exact_title_key is not None
                retained_rows.append(read)
                for key in read_exact:
                    by_exact_match_key.setdefault(key, []).append(idx)
                    by_match_key.setdefault(key, []).append(idx)
                for key in read_prefix:
                    by_match_key.setdefault(key, []).append(idx)
                for key in exact_titles:
                    by_exact_title_key.setdefault(key, []).append(idx)
                    by_title_key.setdefault(key, []).append(idx)
                for key in prefix_titles:
                    if key not in exact_titles:
                        by_title_key.setdefault(key, []).append(idx)
                if allow_unknown_author_read_title_wildcards and unknown_author_key is not None:
                    for key in exact_titles:
                        by_unknown_exact_title_key.setdefault(key, []).append(idx)
                        by_unknown_title_key.setdefault(key, []).append(idx)
                    for key in prefix_titles:
                        if key not in exact_titles:
                            by_unknown_title_key.setdefault(key, []).append(idx)
        return cls(
            match_keys=frozenset(all_match_keys),
            title_keys=frozenset(all_title_keys),
            unknown_author_title_keys=frozenset(unknown_all_titles),
            exact_match_keys=frozenset(exact_match_keys),
            exact_title_keys=frozenset(exact_title_keys),
            unknown_author_exact_title_keys=frozenset(unknown_exact_titles),
            read_author_keys=frozenset(read_author_keys),
            read_countries=frozenset(read_countries),
            _rows=tuple(retained_rows) if retained_rows is not None else None,
            _rows_by_match_key=(
                {key: tuple(indices) for key, indices in by_match_key.items()}
                if by_match_key is not None
                else None
            ),
            _rows_by_exact_match_key=(
                {key: tuple(indices) for key, indices in by_exact_match_key.items()}
                if by_exact_match_key is not None
                else None
            ),
            _rows_by_title_key=(
                {key: tuple(indices) for key, indices in by_title_key.items()}
                if by_title_key is not None
                else None
            ),
            _rows_by_exact_title_key=(
                {key: tuple(indices) for key, indices in by_exact_title_key.items()}
                if by_exact_title_key is not None
                else None
            ),
            _rows_by_unknown_author_title_key=(
                {key: tuple(indices) for key, indices in by_unknown_title_key.items()}
                if by_unknown_title_key is not None
                else None
            ),
            _rows_by_unknown_author_exact_title_key=(
                {
                    key: tuple(indices)
                    for key, indices in by_unknown_exact_title_key.items()
                }
                if by_unknown_exact_title_key is not None
                else None
            ),
        )

    @staticmethod
    def matches_author_keys(candidate, author_keys: Collection[str]) -> bool:
        """Return True if any canonical contributor on ``candidate`` is in ``author_keys``."""

        if not author_keys:
            return False
        for key in book_row_author_identity_keys_readonly(candidate):
            if (_folded_author_match_key(key) or key) in author_keys:
                return True
        author = _row_value(candidate, "author")
        additional_authors = _row_value(candidate, "additional_authors")
        if not (
            (author is None or (type(author) is str and author.isascii()))
            and (
                additional_authors is None
                or (type(additional_authors) is str and additional_authors.isascii())
            )
        ):
            return any(
                key in author_keys
                for key in _folded_author_identity_keys_readonly(
                    author, additional_authors
                )
            )
        return False

    def has_read_author(self, candidate) -> bool:
        """Return True if any canonical contributor on ``candidate`` matches a read author."""

        return self.matches_author_keys(candidate, self.read_author_keys)

    def matching_rows(
        self,
        candidate,
        *,
        candidate_keys: (
            tuple[set[tuple[str, ...]], set[tuple[str, ...]]]
            | WorkIdentityIndex
            | None
        ) = None,
    ) -> list[object]:
        """Return deduplicated indexed rows matching ``candidate`` in original input order."""

        rows = self._rows
        if rows is None:
            raise ValueError(
                "ReadIdentityIndex.matching_rows requires retain_rows=True"
            )
        if not rows:
            return []

        by_match_key = self._rows_by_match_key or {}
        by_exact_match_key = self._rows_by_exact_match_key or {}
        by_title_key = self._rows_by_title_key or {}
        by_exact_title_key = self._rows_by_exact_title_key or {}
        by_unknown_title_key = self._rows_by_unknown_author_title_key or {}
        by_unknown_exact_title_key = self._rows_by_unknown_author_exact_title_key or {}

        if candidate_keys is None:
            (
                cand_exact,
                cand_prefix,
                cand_exact_titles,
                cand_prefix_titles,
                author_keys,
                unknown_author_key,
            ) = _parse_row_identity(candidate)
        else:
            if isinstance(candidate_keys, WorkIdentityIndex):
                cand_exact, cand_prefix = (
                    candidate_keys.exact_keys,
                    candidate_keys.prefix_keys,
                )
            else:
                cand_exact, cand_prefix = candidate_keys
            cand_exact_titles = None
            cand_prefix_titles = None
            author_keys = None
            unknown_author_key = None

        matched_indices: set[int] = set()
        for key in cand_exact:
            bucket = by_match_key.get(key)
            if bucket:
                matched_indices.update(bucket)
        for key in cand_prefix:
            bucket = by_exact_match_key.get(key)
            if bucket:
                matched_indices.update(bucket)
        if matched_indices:
            return [rows[idx] for idx in sorted(matched_indices)]

        if candidate_keys is not None:
            if not self.title_keys:
                return []
            title = _row_value(candidate, "title")
            author = _row_value(candidate, "author")
            additional_authors = _row_value(candidate, "additional_authors")
            author_keys, unknown_author_key = _resolved_author_identity_state(
                author, additional_authors
            )
            if unknown_author_key is not None or (
                author_keys and self.unknown_author_title_keys
            ):
                cand_exact_titles, cand_prefix_titles = (
                    _folded_split_title_keys_readonly(title)
                )
            else:
                return []

        if unknown_author_key is not None:
            assert cand_exact_titles is not None and cand_prefix_titles is not None
            for key in cand_exact_titles:
                bucket = by_title_key.get(key)
                if bucket:
                    matched_indices.update(bucket)
            for key in cand_prefix_titles:
                bucket = by_exact_title_key.get(key)
                if bucket:
                    matched_indices.update(bucket)
            return [rows[idx] for idx in sorted(matched_indices)]

        if author_keys and self.unknown_author_title_keys:
            assert cand_exact_titles is not None and cand_prefix_titles is not None
            for key in cand_exact_titles:
                bucket = by_unknown_title_key.get(key)
                if bucket:
                    matched_indices.update(bucket)
            for key in cand_prefix_titles:
                bucket = by_unknown_exact_title_key.get(key)
                if bucket:
                    matched_indices.update(bucket)
            return [rows[idx] for idx in sorted(matched_indices)]

        return []

    def matches(
        self,
        candidate,
        *,
        candidate_keys: (
            tuple[set[tuple[str, ...]], set[tuple[str, ...]]]
            | WorkIdentityIndex
            | None
        ) = None,
    ) -> bool:
        """Return whether a provider result identifies a known read."""

        if candidate_keys is None:
            (
                cand_exact,
                cand_prefix,
                cand_exact_titles,
                cand_prefix_titles,
                author_keys,
                unknown_author_key,
            ) = _parse_row_identity(candidate)
            if (cand_exact & self.match_keys) or (
                cand_prefix & self.exact_match_keys
            ):
                return True
            if unknown_author_key is not None:
                return bool(
                    (cand_exact_titles & self.title_keys)
                    or (cand_prefix_titles & self.exact_title_keys)
                )
            if author_keys and self.unknown_author_title_keys:
                return bool(
                    (cand_exact_titles & self.unknown_author_title_keys)
                    or (
                        cand_prefix_titles
                        & self.unknown_author_exact_title_keys
                    )
                )
            return False

        if isinstance(candidate_keys, WorkIdentityIndex):
            cand_exact, cand_prefix = (
                candidate_keys.exact_keys,
                candidate_keys.prefix_keys,
            )
        else:
            cand_exact, cand_prefix = candidate_keys

        if (cand_exact & self.match_keys) or (cand_prefix & self.exact_match_keys):
            return True
        if not self.title_keys:
            return False
        title = _row_value(candidate, "title")
        author = _row_value(candidate, "author")
        additional_authors = _row_value(candidate, "additional_authors")
        author_keys, unknown_author_key = _resolved_author_identity_state(
            author, additional_authors
        )
        if unknown_author_key is not None:
            cand_exact_titles, cand_prefix_titles = _folded_split_title_keys_readonly(
                title
            )
            return bool(
                (cand_exact_titles & self.title_keys)
                or (cand_prefix_titles & self.exact_title_keys)
            )
        if author_keys and self.unknown_author_title_keys:
            cand_exact_titles, cand_prefix_titles = _folded_split_title_keys_readonly(
                title
            )
            return bool(
                (cand_exact_titles & self.unknown_author_title_keys)
                or (
                    cand_prefix_titles
                    & self.unknown_author_exact_title_keys
                )
            )
        return False


def book_identity_and_author_key(title: object, author: object) -> tuple[str, str]:
    """Return ``(book_identity(title, author), book_canonical_author_key(author))``."""

    author_key = book_canonical_author_key(author)
    return f"{book_catalog_title_identity_key(title)}\x1f{author_key}", author_key


def book_identity(title: object, author: object) -> str:
    """Return a conservative, deterministic title/author identity."""

    return f"{book_catalog_title_identity_key(title)}\x1f{book_canonical_author_key(author)}"


def book_identity_matches(
    left_title: object,
    left_author: object,
    right_title: object,
    right_author: object,
) -> bool:
    """Return whether two catalog rows likely describe the same work.

    Exact identities remain the primary path. The fallback handles the
    common Goodreads/catalog variants that otherwise leak read books back into
    discovery: generational author suffixes, inline shared contributors, and an
    omitted subtitle. Because this 4-argument helper is also registered as a
    SQLite scalar function, it compares only the passed ``author`` strings and
    does not inspect ``reads.additional_authors``.
    """

    if book_identity(left_title, left_author) == book_identity(right_title, right_author):
        return True
    left_authors, _ = _resolved_author_identity_state(left_author)
    if not left_authors:
        return False
    right_authors, _ = _resolved_author_identity_state(right_author)
    if not right_authors or not (left_authors & right_authors):
        return False
    left_exact, left_prefix = _folded_split_title_keys_readonly(left_title)
    right_exact, right_prefix = _folded_split_title_keys_readonly(right_title)
    if left_exact & right_exact:
        return True
    if left_authors == right_authors:
        return bool((left_exact & right_prefix) or (left_prefix & right_exact))
    return False


def _unpack_candidate_keys(
    query,
    candidate_keys=None,
) -> tuple[set[tuple[str, ...]] | frozenset[tuple[str, ...]], set[tuple[str, ...]] | frozenset[tuple[str, ...]]]:
    if candidate_keys is None:
        return book_row_exact_and_prefix_match_keys(query)
    if hasattr(candidate_keys, "exact_keys") and hasattr(candidate_keys, "prefix_keys"):
        return candidate_keys.exact_keys, candidate_keys.prefix_keys
    return candidate_keys


def _book_row_matcher_keys(
    query,
    candidate_keys=None,
) -> tuple[
    set[tuple[str, ...]] | frozenset[tuple[str, ...]],
    set[tuple[str, ...]] | frozenset[tuple[str, ...]],
]:
    exact_keys, prefix_keys = _unpack_candidate_keys(query, candidate_keys)
    if exact_keys or prefix_keys or query is None:
        return exact_keys, prefix_keys
    title_key = book_catalog_title_identity_key(_row_value(query, "title"))
    author_key = book_canonical_author_key(_row_value(query, "author"))
    if not title_key and not author_key:
        return exact_keys, prefix_keys
    return {("identity_fallback", f"{title_key}\x1f{author_key}")}, prefix_keys


class BookRowIdentityMatcher:
    """Mutable two-tier exact/prefix work-identity matcher over a sequence of book rows."""

    __slots__ = ("_items", "_by_any_key", "_by_exact_key")

    def __init__(self, items=()):
        self._items: list[object] = []
        self._by_any_key: dict[tuple[str, ...], list[int]] = {}
        self._by_exact_key: dict[tuple[str, ...], list[int]] = {}
        for item in items:
            self.add(item)

    @classmethod
    def from_rows(cls, items=()) -> "BookRowIdentityMatcher":
        return cls(items)

    def add(self, item, *, candidate_keys=None) -> int:
        index = len(self._items)
        if index and (index & 127) == 0 and threading.get_ident() != _MAIN_THREAD_ID:
            time.sleep(0.0002)
        self._items.append(item)
        exact_keys, prefix_keys = _book_row_matcher_keys(item, candidate_keys)
        for key in exact_keys:
            self._by_exact_key.setdefault(key, []).append(index)
            self._by_any_key.setdefault(key, []).append(index)
        for key in prefix_keys:
            self._by_any_key.setdefault(key, []).append(index)
        return index

    def update(self, index: int, item, *, candidate_keys=None) -> None:
        self._items[index] = item
        exact_keys, prefix_keys = _book_row_matcher_keys(item, candidate_keys)
        for key in exact_keys:
            exact_bucket = self._by_exact_key.setdefault(key, [])
            if index not in exact_bucket:
                exact_bucket.append(index)
            any_bucket = self._by_any_key.setdefault(key, [])
            if index not in any_bucket:
                any_bucket.append(index)
        for key in prefix_keys:
            any_bucket = self._by_any_key.setdefault(key, [])
            if index not in any_bucket:
                any_bucket.append(index)

    def matching_indices(self, query, *, candidate_keys=None) -> list[int]:
        query_exact, query_prefix = _book_row_matcher_keys(query, candidate_keys)
        matched: set[int] = set()
        for key in query_exact:
            matched.update(self._by_any_key.get(key, ()))
        for key in query_prefix:
            matched.update(self._by_exact_key.get(key, ()))
        return sorted(matched)

    def matching_rows(self, query, *, candidate_keys=None) -> list[object]:
        return [
            self._items[index]
            for index in self.matching_indices(query, candidate_keys=candidate_keys)
        ]

    def matches(self, query, *, candidate_keys=None) -> bool:
        query_exact, query_prefix = _book_row_matcher_keys(query, candidate_keys)
        for key in query_exact:
            if key in self._by_any_key:
                return True
        for key in query_prefix:
            if key in self._by_exact_key:
                return True
        return False


CANDIDATE_QUALITY_IDENTITY_FIELDS: tuple[str, ...] = (
    "quality_openlibrary_work_id",
    "quality_work_id",
    "quality_provider",
    "quality_provider_id",
    "quality_isbn13",
    "quality_isbn10",
    "quality_isbn_verified",
    "quality_status",
    "quality_audit_version",
    "flags_json",
)

CANDIDATE_QUALITY_FLAG_FIELDS: tuple[str, ...] = (
    "flags_json",
    "quality_flags_json",
)

_QUARANTINE_GATED_QUALITY_FIELDS: tuple[tuple[str, str, Any], ...] = (
    ("quality_openlibrary_work_id", "openlibrary_work_id", ""),
    ("quality_work_id", "work_id", ""),
    ("quality_provider", "provider", ""),
    ("quality_provider_id", "provider_id", ""),
    ("quality_isbn13", "isbn13", ""),
    ("quality_isbn10", "isbn10", ""),
    ("quality_isbn_verified", "isbn_verified", 0),
)


def _candidate_quality_available_columns(
    connection=None,
    *,
    available_columns: Collection[str] | None = None,
    has_quality_table: bool = True,
) -> set[str] | None:
    if not has_quality_table:
        return set()
    if available_columns is not None:
        return {str(col) for col in available_columns}
    if connection is None:
        return None
    return {
        str(col[1])
        for col in connection.execute("PRAGMA table_info(candidate_quality)").fetchall()
    }


def candidate_quality_identity_sql_expressions(
    connection=None,
    *,
    available_columns: Collection[str] | None = None,
    has_quality_table: bool = True,
    exclude_quarantined: bool = False,
    table_alias: str = "q",
    missing_verified_expr: str = "0",
    missing_status_expr: str = "''",
) -> tuple[tuple[str, str], ...]:
    """Return ``(alias, sql_expression)`` pairs for ``CANDIDATE_QUALITY_IDENTITY_FIELDS``."""

    available = _candidate_quality_available_columns(
        connection,
        available_columns=available_columns,
        has_quality_table=has_quality_table,
    )

    def _has_col(col: str) -> bool:
        return has_quality_table and (available is None or col in available)

    prefix = f"{table_alias}."
    ol_expr = f"{prefix}openlibrary_work_id" if _has_col("openlibrary_work_id") else "''"
    work_id_expr = f"{prefix}work_id" if _has_col("work_id") else "''"
    provider_expr = f"{prefix}provider" if _has_col("provider") else "''"
    provider_id_expr = f"{prefix}provider_id" if _has_col("provider_id") else "''"
    isbn13_expr = f"{prefix}isbn13" if _has_col("isbn13") else "''"
    isbn10_expr = f"{prefix}isbn10" if _has_col("isbn10") else "''"
    verified_expr = (
        f"COALESCE({prefix}isbn_verified,0)"
        if _has_col("isbn_verified")
        else missing_verified_expr
    )
    status_expr = (
        f"{prefix}quality_status" if _has_col("quality_status") else missing_status_expr
    )
    version_expr = f"{prefix}audit_version" if _has_col("audit_version") else "''"
    flags_expr = f"COALESCE({prefix}flags_json,'[]')" if _has_col("flags_json") else "'[]'"

    if exclude_quarantined and _has_col("quality_status"):
        gate = f"COALESCE({prefix}quality_status,'')!='quarantine'"
        ol_expr = f"CASE WHEN {gate} THEN {ol_expr} ELSE '' END" if ol_expr != "''" else "''"
        work_id_expr = (
            f"CASE WHEN {gate} THEN {work_id_expr} ELSE '' END"
            if work_id_expr != "''"
            else "''"
        )
        provider_expr = (
            f"CASE WHEN {gate} THEN {provider_expr} ELSE '' END"
            if provider_expr != "''"
            else "''"
        )
        provider_id_expr = (
            f"CASE WHEN {gate} THEN {provider_id_expr} ELSE '' END"
            if provider_id_expr != "''"
            else "''"
        )
        isbn13_expr = (
            f"CASE WHEN {gate} THEN {isbn13_expr} ELSE '' END"
            if isbn13_expr != "''"
            else "''"
        )
        isbn10_expr = (
            f"CASE WHEN {gate} THEN {isbn10_expr} ELSE '' END"
            if isbn10_expr != "''"
            else "''"
        )
        verified_expr = (
            f"CASE WHEN {gate} THEN {verified_expr} ELSE 0 END"
            if verified_expr != missing_verified_expr
            else missing_verified_expr
        )

    return (
        ("quality_openlibrary_work_id", ol_expr),
        ("quality_work_id", work_id_expr),
        ("quality_provider", provider_expr),
        ("quality_provider_id", provider_id_expr),
        ("quality_isbn13", isbn13_expr),
        ("quality_isbn10", isbn10_expr),
        ("quality_isbn_verified", verified_expr),
        ("quality_status", status_expr),
        ("quality_audit_version", version_expr),
        ("flags_json", flags_expr),
    )


def candidate_quality_identity_projection(
    connection=None,
    *,
    available_columns: Collection[str] | None = None,
    has_quality_table: bool = True,
    exclude_quarantined: bool = False,
    table_alias: str = "q",
    missing_verified_expr: str = "0",
    missing_status_expr: str = "''",
) -> str:
    """Return SQL SELECT expressions projecting ``candidate_quality`` identity fields."""

    expressions = candidate_quality_identity_sql_expressions(
        connection,
        available_columns=available_columns,
        has_quality_table=has_quality_table,
        exclude_quarantined=exclude_quarantined,
        table_alias=table_alias,
        missing_verified_expr=missing_verified_expr,
        missing_status_expr=missing_status_expr,
    )
    return ",".join(f"{expr} AS {alias}" for alias, expr in expressions)


def candidate_quality_identity_json_array_projection(
    connection=None,
    *,
    leading_fields: Sequence[tuple[str, str]] = (),
    available_columns: Collection[str] | None = None,
    has_quality_table: bool = True,
    exclude_quarantined: bool = False,
    table_alias: str = "q",
) -> tuple[str, str, tuple[str, ...]]:
    """Return ``(json_array_sql, select_projection_sql, field_names)`` for candidate identity."""

    quality_expressions = candidate_quality_identity_sql_expressions(
        connection,
        available_columns=available_columns,
        has_quality_table=has_quality_table,
        exclude_quarantined=exclude_quarantined,
        table_alias=table_alias,
    )
    all_fields = (*leading_fields, *quality_expressions)
    json_array_sql = f"json_array({','.join(expr for _alias, expr in all_fields)})"
    select_projection_sql = ",".join(
        f"{expr} AS {alias}" for alias, expr in quality_expressions
    )
    field_names = tuple(alias for alias, _expr in all_fields)
    return json_array_sql, select_projection_sql, field_names


def enrich_candidate_with_quality_identity(
    candidate: Mapping[str, Any],
    quality_row: Mapping[str, Any] | None = None,
    *,
    exclude_quarantined: bool = True,
) -> dict[str, Any]:
    """Attach canonical ``CANDIDATE_QUALITY_IDENTITY_FIELDS`` to a candidate mapping."""

    row = dict(candidate)
    q: Mapping[str, Any] = quality_row or {}
    q_status = str(q.get("quality_status") or row.get("quality_status") or "")
    clear_quarantined = exclude_quarantined and q_status == "quarantine"
    if clear_quarantined:
        for target_field, _source_field, empty_value in _QUARANTINE_GATED_QUALITY_FIELDS:
            row[target_field] = empty_value
    else:
        for target_field, source_field, empty_value in _QUARANTINE_GATED_QUALITY_FIELDS:
            row.setdefault(target_field, q.get(source_field) or empty_value)
    row["quality_status"] = q_status
    row.setdefault("quality_audit_version", q.get("audit_version") or "")
    raw_flags = row.get("flags_json")
    if raw_flags is None:
        raw_flags = q.get("flags_json")
    if raw_flags is None:
        raw_flags = row.get("quality_flags_json")
    row["flags_json"] = raw_flags if raw_flags is not None else "[]"
    return row


def enrich_candidates_with_quality_identity(
    candidates: Sequence[Mapping[str, Any]],
    quality_rows: Sequence[Mapping[str, Any]],
    *,
    exclude_quarantined: bool = True,
) -> list[dict[str, Any]]:
    """Enrich candidate mappings with canonical ``candidate_quality`` identity fields."""

    quality_by_cid: dict[int, Mapping[str, Any]] = {}
    for q in quality_rows:
        cid = q.get("candidate_id")
        if cid is not None and not isinstance(cid, bool):
            try:
                quality_by_cid[int(cid)] = q
            except (TypeError, ValueError, OverflowError):
                continue

    enriched: list[dict[str, Any]] = []
    for cand in candidates:
        cid_raw = cand.get("id")
        q: Mapping[str, Any] | None = None
        if cid_raw is not None and not isinstance(cid_raw, bool):
            try:
                q = quality_by_cid.get(int(cid_raw))
            except (TypeError, ValueError, OverflowError):
                q = None
        enriched.append(
            enrich_candidate_with_quality_identity(
                cand, q, exclude_quarantined=exclude_quarantined
            )
        )
    return enriched


def match_candidates_by_read_id(
    projected_reads: Sequence[Mapping[str, Any]],
    candidates: Sequence[dict[str, Any]],
    *,
    allow_unknown_author_read_title_wildcards: bool = False,
) -> dict[int, list[dict[str, Any]]]:
    """Match candidate rows to projected read rows, preserving candidate order."""

    if not projected_reads or not candidates:
        return {}
    slice_index = ReadIdentityIndex.from_reads(
        projected_reads,
        allow_unknown_author_read_title_wildcards=allow_unknown_author_read_title_wildcards,
    )
    indexed_candidates: list[
        tuple[int, dict[str, Any], set[tuple[str, ...]], set[tuple[str, ...]]]
    ] = []
    for order_idx, candidate in enumerate(candidates):
        cand_exact, cand_prefix = book_row_exact_and_prefix_match_keys(candidate)
        if slice_index.matches(candidate, candidate_keys=(cand_exact, cand_prefix)):
            indexed_candidates.append((order_idx, candidate, cand_exact, cand_prefix))
    if not indexed_candidates:
        return {}

    by_exact_match_key: dict[tuple[str, ...], list[tuple[int, dict[str, Any]]]] = defaultdict(list)
    by_any_match_key: dict[tuple[str, ...], list[tuple[int, dict[str, Any]]]] = defaultdict(list)
    unknown_cand_by_exact_title: dict[str, list[tuple[int, dict[str, Any]]]] = defaultdict(list)
    unknown_cand_by_any_title: dict[str, list[tuple[int, dict[str, Any]]]] = defaultdict(list)
    known_cand_by_exact_title: dict[str, list[tuple[int, dict[str, Any]]]] = defaultdict(list)
    known_cand_by_any_title: dict[str, list[tuple[int, dict[str, Any]]]] = defaultdict(list)

    for order_idx, candidate, cand_exact, cand_prefix in indexed_candidates:
        entry = (order_idx, candidate)
        for key in cand_exact:
            by_exact_match_key[key].append(entry)
            by_any_match_key[key].append(entry)
        for key in cand_prefix:
            by_any_match_key[key].append(entry)

        cand_exact_titles, cand_prefix_titles = _split_title_match_keys(candidate.get("title"))
        if _is_unknown_author_row(candidate):
            for title_key in cand_exact_titles:
                unknown_cand_by_exact_title[title_key].append(entry)
                unknown_cand_by_any_title[title_key].append(entry)
            for title_key in cand_prefix_titles:
                unknown_cand_by_any_title[title_key].append(entry)
        elif allow_unknown_author_read_title_wildcards and book_row_author_identity_keys(
            candidate
        ):
            for title_key in cand_exact_titles:
                known_cand_by_exact_title[title_key].append(entry)
                known_cand_by_any_title[title_key].append(entry)
            for title_key in cand_prefix_titles:
                known_cand_by_any_title[title_key].append(entry)

    matches_by_read_id: dict[int, list[dict[str, Any]]] = {}
    for read in projected_reads:
        try:
            read_id = int(read["id"])
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        matched_by_order: dict[int, dict[str, Any]] = {}
        read_exact, read_prefix = book_row_exact_and_prefix_match_keys(read)
        for key in read_exact:
            for order_idx, candidate in by_any_match_key.get(key, ()):
                matched_by_order[order_idx] = candidate
        for key in read_prefix:
            for order_idx, candidate in by_exact_match_key.get(key, ()):
                matched_by_order[order_idx] = candidate

        read_exact_titles, read_prefix_titles = _split_title_match_keys(read.get("title"))
        for title_key in read_exact_titles:
            for order_idx, candidate in unknown_cand_by_any_title.get(title_key, ()):
                matched_by_order[order_idx] = candidate
        for title_key in read_prefix_titles:
            for order_idx, candidate in unknown_cand_by_exact_title.get(title_key, ()):
                matched_by_order[order_idx] = candidate

        if allow_unknown_author_read_title_wildcards and _is_unknown_author_row(read):
            for title_key in read_exact_titles:
                for order_idx, candidate in known_cand_by_any_title.get(title_key, ()):
                    matched_by_order[order_idx] = candidate
            for title_key in read_prefix_titles:
                for order_idx, candidate in known_cand_by_exact_title.get(title_key, ()):
                    matched_by_order[order_idx] = candidate

        if matched_by_order:
            matches_by_read_id[read_id] = [
                matched_by_order[idx] for idx in sorted(matched_by_order)
            ]
    return matches_by_read_id
