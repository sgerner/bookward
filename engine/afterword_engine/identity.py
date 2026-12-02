"""Conservative identities used to keep read books out of recommendations."""

import hashlib
import json
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from urllib.parse import urlparse

from .isbn import isbn_parts

_IMPORT_WORKER_YIELD_HOOK: Callable[[], None] | None = None
_ASCII_NON_ALNUM_TO_SPACE = str.maketrans(
    {code: 32 for code in range(128) if not chr(code).isalnum()}
)


def set_import_worker_yield_hook(hook: Callable[[], None] | None) -> None:
    """Register a cooperative yield callback invoked during bulk lookup scans."""
    global _IMPORT_WORKER_YIELD_HOOK
    _IMPORT_WORKER_YIELD_HOOK = hook


_UNABRIDGED = re.compile(r"\s*\(\s*unabridged\s*\)\s*$", re.IGNORECASE)
_SERIES_WORD_NUMBER = (
    r"(?:one|two|three|four|five|six|seven|eight|nine|ten|"
    r"eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|"
    r"twenty(?:\s*-\s*(?:one|two|three|four|five|six|seven|eight|nine))?|"
    r"first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|"
    r"i{1,3}|iv|vi{0,3}|ix|x)"
)
_SERIES_NUMBER = rf"(?:\d+(?:\.\d+)?|{_SERIES_WORD_NUMBER})"
_AUDIO_SERIES = re.compile(
    rf"^(?P<base>.+?)(?:\s*:\s*|\s+(?:-|–|—)\s+)(?P<series>[^:]+?),\s*(?P<unit>book|vol(?:ume)?\.?)\s+#?\s*(?P<num>{_SERIES_NUMBER})\s*$",
    re.IGNORECASE,
)
_COLON_BOOK_OF_SERIES = re.compile(
    rf"^(?P<base>.+?)(?:\s*:\s*|\s+(?:-|–|—)\s+)(?P<unit>book|vol(?:ume)?\.?)\s+#?\s*(?P<num>{_SERIES_NUMBER})\s+of\s+(?P<series>[^:()]+?)\s*$",
    re.IGNORECASE,
)
_PARENTHETICAL_SERIES = re.compile(
    rf"^(?P<base>.+?)\s*\(\s*(?:(?P<series>[^()]*?)(?:\s*[,;:\-–—]\s*|\s+))?"
    rf"(?:#\s*(?P<hash_num>\d+(?:\.\d+)?)|\b(?P<unit>book|vol(?:ume)?\.?)\s+#?\s*(?P<unit_num>{_SERIES_NUMBER}))\s*\)\s*$",
    re.IGNORECASE,
)
_BARE_TRAILING_VOLUME = re.compile(
    rf"^(?P<base>.+?)(?:\s*[,;:\-–—]\s*|\s+)"
    rf"(?:#\s*(?P<hash_num>\d+(?:\.\d+)?)|\b(?P<unit>book|vol(?:ume)?\.?)\s+#?\s*(?P<unit_num>{_SERIES_NUMBER}))\s*$",
    re.IGNORECASE,
)
_TRAILING_PAREN = re.compile(r"^(.*?)\s*\(([^()]+)\)\s*$")
_TITLE_SEPARATOR = re.compile(r"\s+(?:-|–|—)\s+|\s*:\s*")
_RIGHT_TITLE_SEPARATOR = re.compile(r"^(.*)(?:\s+(?:-|–|—)\s+|\s*:\s*)(.+?)\s*$")
_AUTHOR_SUFFIXES = {"jr", "sr", "ii", "iii", "iv", "v", "vi", "vii", "viii"}
_AUTHOR_ROLE_NOTE = re.compile(r"\s*\((?:goodreads\s+)?author\)", re.IGNORECASE)
_AUTHOR_SEPARATOR = re.compile(
    r"\s*(?:,|;|&|/|\band\b|\bwith\b)\s*",
    re.IGNORECASE,
)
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

    if isinstance(item, dict):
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


def _normalize_series_number(raw: object) -> str | None:
    text = unicodedata.normalize("NFKC", str(raw or "")).strip().casefold()
    if not text:
        return None
    if re.fullmatch(r"\d+", text):
        return str(int(text))
    if re.fullmatch(r"\d+\.\d+", text):
        integer_part, frac_part = text.split(".", 1)
        frac_trimmed = frac_part.rstrip("0")
        return str(int(integer_part)) if not frac_trimmed else f"{int(integer_part)}.{frac_trimmed}"
    word_key = canonical_part(text)
    return _SERIES_WORD_TO_NUMBER.get(word_key)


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


def _has_title_separator_char(value: str) -> bool:
    return ":" in value or "-" in value or "–" in value or "—" in value


def _strip_repeated_series_parenthetical(value: str) -> str:
    if not value.endswith(")") or "(" not in value:
        return value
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


def _strip_parenthetical_series(value: str) -> str:
    if not value.endswith(")") or "(" not in value:
        return value
    match = _PARENTHETICAL_SERIES.match(value)
    if not match:
        return value
    base_raw = (match.group("base") or "").strip()
    series_raw = (match.group("series") or "").strip()
    num_raw = match.group("hash_num") or match.group("unit_num") or ""
    volume = _normalize_series_number(num_raw)
    if not base_raw or not volume:
        return value
    if volume != "1" and _series_matches_base_title(base_raw, series_raw):
        return value
    return base_raw


def _strip_audio_series(value: str) -> str:
    if not _has_title_separator_char(value):
        return value
    match = _AUDIO_SERIES.match(value)
    if not match:
        return value
    base_raw = (match.group("base") or "").strip()
    series_raw = (match.group("series") or "").strip()
    volume = _normalize_series_number(match.group("num"))
    if not base_raw or not volume:
        return value
    if volume != "1" and _series_matches_base_title(base_raw, series_raw):
        return value
    return base_raw


def _strip_colon_book_of_series(value: str) -> str:
    if not _has_title_separator_char(value):
        return value
    match = _COLON_BOOK_OF_SERIES.match(value)
    if not match:
        return value
    base_raw = (match.group("base") or "").strip()
    volume = _normalize_series_number(match.group("num"))
    series_raw = (match.group("series") or "").strip()
    if not base_raw or not canonical_part(series_raw) or not volume:
        return value
    if volume != "1" and _series_matches_base_title(base_raw, series_raw):
        return value
    return base_raw


_MAX_IDENTITY_CACHE_CHARS = 512


def _title_without_format_suffix_uncached(raw: str) -> str:
    value = raw.strip() if raw.isascii() else unicodedata.normalize("NFKC", raw).strip()
    while value:
        updated = value
        if updated.endswith(")"):
            updated = _UNABRIDGED.sub("", updated).strip()
            updated = _strip_parenthetical_series(updated).strip()
            updated = _strip_repeated_series_parenthetical(updated).strip()
        if _has_title_separator_char(updated):
            updated = _strip_audio_series(updated).strip()
            updated = _strip_colon_book_of_series(updated).strip()
        if updated == value:
            break
        value = updated
    return value


@lru_cache(maxsize=32768)
def _title_without_format_suffix_str(raw: str) -> str:
    return _title_without_format_suffix_uncached(raw)


def _title_without_format_suffix(title: object) -> str:
    if not title:
        return ""
    raw = title if isinstance(title, str) else str(title)
    if len(raw) <= _MAX_IDENTITY_CACHE_CHARS:
        return _title_without_format_suffix_str(raw)
    return _title_without_format_suffix_uncached(raw)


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


_EMPTY_SERIES_INFO = SeriesTitleInfo("", "", None, "", False)
_EMPTY_SERIES_INFO_TUPLE: tuple[str, str, str | None, str, bool] = (
    "",
    "",
    None,
    "",
    False,
)


def _extract_series_info_uncached(raw: str) -> SeriesTitleInfo:
    cleaned = raw.strip() if raw.isascii() else unicodedata.normalize("NFKC", raw).strip()
    while cleaned and cleaned.endswith(")"):
        next_cleaned = _UNABRIDGED.sub("", cleaned).strip()
        if next_cleaned == cleaned:
            break
        cleaned = next_cleaned
    if not cleaned:
        return _EMPTY_SERIES_INFO

    has_paren = cleaned.endswith(")") and "(" in cleaned
    has_sep = _has_title_separator_char(cleaned)
    lower_cleaned = cleaned.lower() if cleaned.isascii() else cleaned.casefold()
    may_have_bare_volume = (
        "#" in cleaned or "book" in lower_cleaned or "vol" in lower_cleaned
    )

    candidates: list[tuple[re.Pattern[str], str]] = []
    if has_paren:
        candidates.append((_PARENTHETICAL_SERIES, "paren"))
    if has_sep:
        candidates.append((_AUDIO_SERIES, "audio"))
        candidates.append((_COLON_BOOK_OF_SERIES, "colon_of"))
    if may_have_bare_volume:
        candidates.append((_BARE_TRAILING_VOLUME, "bare"))

    for pattern, kind in candidates:
        match = pattern.match(cleaned)
        if not match:
            continue
        groups = match.groupdict()
        base_raw = (groups.get("base") or "").strip()
        series_raw = (groups.get("series") or "").strip()
        num_raw = groups.get("hash_num") or groups.get("unit_num") or groups.get("num") or ""
        volume = _normalize_series_number(num_raw)
        if not base_raw or not volume:
            continue
        raw_unit = (groups.get("unit") or "#").strip().casefold().rstrip(".")
        unit = "vol" if raw_unit.startswith("vol") else "book" if raw_unit == "book" else "#"
        series_clean = "" if canonical_part(series_raw) in _GENERIC_SERIES_PLACEHOLDERS else series_raw
        matches_base = _series_matches_base_title(base_raw, series_raw if kind != "bare" else "")
        return SeriesTitleInfo(
            base_title=base_raw,
            series_name=series_clean,
            volume=volume,
            volume_unit=unit,
            base_matches_series=matches_base,
        )

    if has_paren:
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


@lru_cache(maxsize=32768)
def _extract_series_info_str(raw: str) -> tuple[str, str, str | None, str, bool]:
    info = _extract_series_info_uncached(raw)
    if info is _EMPTY_SERIES_INFO:
        return _EMPTY_SERIES_INFO_TUPLE
    return (
        info.base_title,
        info.series_name,
        info.volume,
        info.volume_unit,
        info.base_matches_series,
    )


def extract_series_info(title: object) -> SeriesTitleInfo:
    """Parse explicit series name and volume markers without guessing unnumbered order."""

    if not title:
        return _EMPTY_SERIES_INFO
    raw = title if isinstance(title, str) else str(title)
    if len(raw) <= _MAX_IDENTITY_CACHE_CHARS:
        tup = _extract_series_info_str(raw)
        if tup is _EMPTY_SERIES_INFO_TUPLE:
            return _EMPTY_SERIES_INFO
        return SeriesTitleInfo(*tup)
    return _extract_series_info_uncached(raw)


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


def derive_series_label(title: object, raw_subjects: object = None) -> str | None:
    """Derive a stateless read-only series badge from title markers or `series:` tags."""

    from .subjects import extract_series_subjects

    info = extract_series_info(title)
    tag_series_name = ""
    tag_volume: str | None = None
    for raw_tag in extract_series_subjects(raw_subjects, limit=2):
        tag_body = re.sub(r"^series\s*:\s*", "", raw_tag, flags=re.IGNORECASE).strip()
        tag_info = extract_series_info(tag_body)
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
    if series_display and volume:
        return f"{series_display} #{volume}"
    if volume:
        prefix = "Vol." if info.volume_unit == "vol" else "Book"
        return f"{prefix} {volume}"
    if series_display:
        return series_display
    return None


def _canonical_part_uncached(raw: str) -> str:
    if not raw:
        return ""
    if raw.isascii():
        return " ".join(raw.lower().translate(_ASCII_NON_ALNUM_TO_SPACE).split())
    folded = unicodedata.normalize("NFKC", raw).casefold()
    # Treat punctuation as spacing. This makes initials such as "N. K." and
    # "N K" equivalent without merging adjacent substantive words.
    chars = [char if (char.isalnum() or char.isspace()) else " " for char in folded]
    return " ".join("".join(chars).split())


@lru_cache(maxsize=32768)
def _canonical_part_str(raw: str) -> str:
    return _canonical_part_uncached(raw)


def canonical_part(value: object) -> str:
    """Canonicalize text into stable lowercase alphanumeric word tokens."""

    if not value:
        return ""
    raw = value if isinstance(value, str) else str(value)
    if len(raw) <= _MAX_IDENTITY_CACHE_CHARS:
        return _canonical_part_str(raw)
    return _canonical_part_uncached(raw)


def _book_catalog_title_identity_key_uncached(raw: str) -> str:
    series_info = extract_series_info(raw)
    if (
        series_info.volume
        and series_info.volume != "1"
        and series_info.base_matches_series
    ):
        base_canon = canonical_part(_title_without_format_suffix(series_info.base_title))
        if base_canon:
            return canonical_part(f"{base_canon} volume {series_info.volume}")
    return canonical_part(_title_without_format_suffix(raw))


@lru_cache(maxsize=32768)
def _book_catalog_title_identity_key_str(raw: str) -> str:
    return _book_catalog_title_identity_key_uncached(raw)


def book_catalog_title_identity_key(value: object) -> str:
    """Return a full catalog title key after removing only known format suffixes.

    The suffix rules cover parenthetical series numbering and common audiobook
    labels. The function deliberately keeps all substantive title and subtitle
    words, so ``Dune`` and ``Dune: Messiah`` remain distinct, and normalizes
    series-named Volume 2+ markers (e.g. ``Heartstopper (Heartstopper, #2)`` and
    ``Heartstopper (Vol. 2)``) to a shared volume-scoped key.
    """

    if not value:
        return ""
    raw = value if isinstance(value, str) else str(value)
    if len(raw) <= _MAX_IDENTITY_CACHE_CHARS:
        return _book_catalog_title_identity_key_str(raw)
    return _book_catalog_title_identity_key_uncached(raw)


def _canonical_author_uncached(raw: str) -> str:
    tokens = canonical_part(raw).split()
    # Initials are equivalent with or without separators: R.F. Kuang and
    # R. F. Kuang both become "rf kuang".
    initials = []
    while tokens and len(tokens[0]) == 1:
        initials.append(tokens.pop(0))
    if initials:
        tokens.insert(0, "".join(initials))
    return " ".join(tokens)


@lru_cache(maxsize=32768)
def _canonical_author_str(raw: str) -> str:
    return _canonical_author_uncached(raw)


def _canonical_author(value: object) -> str:
    if not value:
        return ""
    raw = value if isinstance(value, str) else str(value)
    if len(raw) <= _MAX_IDENTITY_CACHE_CHARS:
        return _canonical_author_str(raw)
    return _canonical_author_uncached(raw)


def _author_match_key_uncached(raw: str) -> str:
    tokens = _canonical_author(raw).split()
    while len(tokens) >= 2 and tokens[-2:] == ["et", "al"]:
        tokens = tokens[:-2]
    while tokens and tokens[-1] in _AUTHOR_SUFFIXES:
        tokens.pop()
    return " ".join(tokens)


@lru_cache(maxsize=32768)
def _author_match_key_str(raw: str) -> str:
    return _author_match_key_uncached(raw)


def _author_match_key(value: object) -> str:
    """Normalize harmless generational suffix differences in author names."""

    if not value:
        return ""
    raw = value if isinstance(value, str) else str(value)
    if len(raw) <= _MAX_IDENTITY_CACHE_CHARS:
        return _author_match_key_str(raw)
    return _author_match_key_uncached(raw)


def book_author_identity_key(value: object) -> str:
    """Return a normalized author key for bounded catalog lookups."""

    return _author_match_key(value)


def _author_identity_keys_single_uncached(raw: str) -> tuple[str, ...]:
    text = raw.strip() if raw.isascii() else unicodedata.normalize("NFKC", raw).strip()
    if not text:
        return ()
    if "(" in text:
        text = _AUTHOR_ROLE_NOTE.sub("", text).strip()
        if not text:
            return ()
    segments = [part.strip() for part in _AUTHOR_SEPARATOR.split(text) if part.strip()]
    normalized_segments = [
        key
        for segment in segments
        if (key := _author_match_key(segment)) and key not in _NON_AUTHOR_KEYS
    ]
    if not normalized_segments:
        return ()
    if len(normalized_segments) == 1:
        return (normalized_segments[0],)
    full_contributors = [
        key for key in normalized_segments if len(key.split()) >= 2
    ]
    if full_contributors:
        return tuple(dict.fromkeys(full_contributors))
    fallback = _author_match_key(text)
    if fallback and fallback not in _NON_AUTHOR_KEYS:
        return (fallback,)
    return ()


@lru_cache(maxsize=32768)
def _author_identity_keys_single(raw: str) -> tuple[str, ...]:
    return _author_identity_keys_single_uncached(raw)


def book_author_identity_keys(*values: object) -> set[str]:
    """Return normalized contributor keys for primary and secondary author fields."""

    keys: set[str] = set()
    for raw_value in values:
        if not raw_value:
            continue
        raw = raw_value if isinstance(raw_value, str) else str(raw_value)
        keys.update(
            _author_identity_keys_single(raw)
            if len(raw) <= _MAX_IDENTITY_CACHE_CHARS
            else _author_identity_keys_single_uncached(raw)
        )
    return keys


def book_row_author_identity_keys(item) -> set[str]:
    """Return normalized contributor keys for a read, shelf, or candidate row.

    ``reads`` and ``goodreads_shelf_items`` store a separate
    ``additional_authors`` column populated by Goodreads CSV imports (with no
    historical backfill prior to CSV re-import), whereas ``candidates`` only
    stores ``author``. Secondary-author matching via ``additional_authors`` is
    therefore asymmetric unless co-authors also appear inline in
    ``candidates.author`` or the rows match by ISBN or verified work ID.
    """

    return book_author_identity_keys(
        _row_value(item, "author"),
        _row_value(item, "additional_authors"),
    )


def _is_explicit_genre_or_edition_subtitle(subtitle: str) -> bool:
    raw = subtitle.strip()
    if not raw or _TITLE_SEPARATOR.search(raw):
        return False
    if _NUMBERED_SERIES_SUBTITLE.match(raw):
        return False
    sub = canonical_part(raw)
    if not sub:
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


_EMPTY_SPLIT_TITLE_KEYS: tuple[tuple[str, ...], tuple[str, ...]] = ((), ())


def _split_title_match_keys_str(raw: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    title = _title_without_format_suffix(raw)
    if not title:
        return _EMPTY_SPLIT_TITLE_KEYS
    exact_raw: set[str] = set()
    prefix_raw: set[str] = set()
    variants = [title]

    current = title
    while current:
        if current.endswith(")") and "(" in current:
            paren_match = _TRAILING_PAREN.match(current)
            if paren_match and _is_explicit_genre_or_edition_subtitle(paren_match.group(2)):
                stripped = _title_without_format_suffix(paren_match.group(1))
                if stripped and stripped != current:
                    variants.append(stripped)
                    current = stripped
                    continue
        if _has_title_separator_char(current):
            right_match = _RIGHT_TITLE_SEPARATOR.match(current)
            if right_match and _is_explicit_genre_or_edition_subtitle(right_match.group(2)):
                stripped = _title_without_format_suffix(right_match.group(1))
                if stripped and stripped != current:
                    variants.append(stripped)
                    current = stripped
                    continue
        break

    series_info = extract_series_info(raw)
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
        if not _has_title_separator_char(variant):
            continue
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
            subtitle_shaped = (
                bool(_ARTICLE_LED_SUBTITLE.match(subtitle))
                and not bool(_NUMBERED_SERIES_SUBTITLE.match(subtitle))
            )
            if subtitle_shaped and (len(words) >= 3 or distinctive_two_word_title):
                prefix_raw.add(prefix)

    exact_keys = _expand_title_aliases(exact_raw)
    prefix_keys = _expand_title_aliases(prefix_raw) - exact_keys
    return tuple(exact_keys), tuple(prefix_keys)


@lru_cache(maxsize=32768)
def _split_title_match_keys_cached(
    raw: str,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    return _split_title_match_keys_str(raw)


def _split_title_match_fields(
    value: object,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    if not value:
        return _EMPTY_SPLIT_TITLE_KEYS
    raw = value if isinstance(value, str) else str(value)
    if len(raw) <= _MAX_IDENTITY_CACHE_CHARS:
        return _split_title_match_keys_cached(raw)
    return _split_title_match_keys_str(raw)


def _split_title_match_keys(value: object) -> tuple[set[str], set[str]]:
    """Return ``(exact_keys, prefix_keys)`` for a book title.

    ``exact_keys`` cover the full title after format/series normalization plus
    explicit genre or edition subtitle variants (e.g. ``Piranesi: A Novel``,
    ``Dune: Deluxe Edition``). ``prefix_keys`` hold heuristic article-led
    omitted-subtitle prefixes on longer or distinctive titles so a bare title
    matches its subtitled edition without allowing two distinct subtitle
    sequels (e.g. ``The Dark Tower: The Gunslinger`` and ``The Dark Tower: The
    Drawing of the Three``) to match each other via a shared prefix.
    """

    exact_keys, prefix_keys = _split_title_match_fields(value)
    return set(exact_keys), set(prefix_keys)


def _title_match_keys(value: object) -> set[str]:
    """Return the full title and a safe subtitle-free comparison key.

    Catalogs frequently disagree about whether a subtitle is included. The
    prefix is accepted for subtitle-shaped, article-led extensions when the
    base has at least three words, or two words with one unusually distinctive
    long word, and for explicit genre or edition subtitles on shorter titles.
    Number-led series titles such as ``The Lord of the Rings: The Two Towers``
    are kept distinct, as are short series titles such as ``Dune`` and ``Dune:
    Messiah``.
    """

    exact_keys, prefix_keys = _split_title_match_fields(value)
    return set(exact_keys) | set(prefix_keys)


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


def _isbn_match_keys(item) -> set[tuple[str, str]]:
    """Return validated, edition-level identifiers for a catalog row."""

    keys: set[tuple[str, str]] = set()
    for field in (
        "isbn",
        "isbn10",
        "isbn13",
    ):
        value = _row_value(item, field)
        if not value:
            continue
        isbn13, _isbn10 = isbn_parts(value)
        if isbn13:
            # isbn_parts maps a valid ISBN-10 to its ISBN-13 equivalent, so
            # both representations share one key without relying on titles.
            keys.add(("isbn", isbn13))
    if _quality_isbn_usable(item):
        for field in ("quality_isbn10", "quality_isbn13"):
            value = _row_value(item, field)
            if not value:
                continue
            isbn13, _isbn10 = isbn_parts(value)
            if isbn13:
                keys.add(("isbn", isbn13))
    return keys


def _extract_openlibrary_work_token(value: object, *, allow_bare: bool = False) -> str:
    raw = str(value or "").strip()
    if not raw:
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
    for field in ("openlibrary_work_id", "quality_openlibrary_work_id"):
        token = _extract_openlibrary_work_token(_row_value(item, field), allow_bare=True)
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
    for field in ("quality_work_id", "work_id"):
        raw = str(_row_value(item, field) or "").strip()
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


def _author_title_keys_for_row(
    title_keys: set[str] | frozenset[str],
    author: object,
    additional_authors: object = "",
    *,
    include_individual_contributors: bool = True,
) -> set[tuple[str, str]]:
    if not title_keys:
        return set()
    author_keys = book_author_identity_keys(author, additional_authors)
    if author_keys:
        full_author_key = f"set:{'&'.join(sorted(author_keys))}"
        emitted_authors = (
            set(author_keys) | {full_author_key}
            if include_individual_contributors
            else {full_author_key}
        )
        return {
            (author_key, title_key)
            for author_key in emitted_authors
            for title_key in title_keys
        }
    raw_primary = canonical_part(author)
    raw_secondary = canonical_part(additional_authors)
    if raw_primary in {"", "unknown author"} and not raw_secondary:
        return {(raw_primary, title_key) for title_key in title_keys}
    return set()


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

    title = _row_value(item, "title")
    author = _row_value(item, "author")
    additional_authors = _row_value(item, "additional_authors")
    exact_titles, prefix_titles = _split_title_match_fields(title)
    exact_keys: set[tuple[str, ...]] = set(
        _author_title_keys_for_row(
            exact_titles,
            author,
            additional_authors,
            include_individual_contributors=True,
        )
    )
    exact_keys.update(_isbn_match_keys(item))
    exact_keys.update(_work_match_keys(item))
    prefix_keys: set[tuple[str, ...]] = (
        set(
            _author_title_keys_for_row(
                prefix_titles,
                author,
                additional_authors,
                include_individual_contributors=False,
            )
        )
        - exact_keys
    )
    return exact_keys, prefix_keys


def book_row_identity_match_keys(item) -> set[tuple[str, ...]]:
    """Return title and stable catalog keys for a read or candidate row."""

    exact_keys, prefix_keys = book_row_exact_and_prefix_match_keys(item)
    return exact_keys | prefix_keys


def book_openlibrary_work_id(item) -> str:
    """Return a normalized Open Library work URL when the row has one."""

    for field in ("openlibrary_work_id", "quality_openlibrary_work_id"):
        token = _extract_openlibrary_work_token(_row_value(item, field), allow_bare=True)
        if token:
            return f"/works/{token}"
    provider = str(
        _row_value(item, "quality_provider")
        or _row_value(item, "work_id_provider")
        or _row_value(item, "provider")
        or ""
    ).strip().casefold().replace(" ", "_")
    for field in ("quality_work_id", "work_id"):
        token = _extract_openlibrary_work_token(
            _row_value(item, field), allow_bare=(provider == "openlibrary")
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
    if book_row_author_identity_keys(item):
        return False
    raw_primary = canonical_part(_row_value(item, "author"))
    raw_secondary = canonical_part(_row_value(item, "additional_authors"))
    return raw_primary in {"", "unknown author"} and not raw_secondary


def book_identity_match_keys(
    title: object,
    author: object,
    additional_authors: object = "",
) -> set[tuple[str, str]]:
    """Return indexed keys used by the conservative same-work matcher."""

    exact_titles, prefix_titles = _split_title_match_fields(title)
    return _author_title_keys_for_row(
        exact_titles,
        author,
        additional_authors,
        include_individual_contributors=True,
    ) | _author_title_keys_for_row(
        prefix_titles,
        author,
        additional_authors,
        include_individual_contributors=False,
    )


def _emitted_author_sets(
    author: object,
    additional_authors: object = "",
) -> tuple[set[str], set[str]]:
    author_keys = book_author_identity_keys(author, additional_authors)
    if author_keys:
        if len(author_keys) == 1:
            only = next(iter(author_keys))
            full_author_key = f"set:{only}"
        else:
            full_author_key = f"set:{'&'.join(sorted(author_keys))}"
        return author_keys | {full_author_key}, {full_author_key}
    raw_primary = canonical_part(author)
    raw_secondary = canonical_part(additional_authors)
    if raw_primary in {"", "unknown author"} and not raw_secondary:
        single = {raw_primary}
        return single, single
    return set(), set()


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
    indexed_author_keys: frozenset[str] | None = None
    has_isbn_keys: bool = True
    has_work_keys: bool = True

    @classmethod
    def from_rows(cls, items) -> "AsymmetricIdentityLookup":
        exact_keys_set: set[tuple[str, ...]] = set()
        any_keys_set: set[tuple[str, ...]] = set()
        by_exact: dict[tuple[str, ...], list[object]] = {}
        by_any: dict[tuple[str, ...], list[object]] = {}
        author_first_tokens: set[str] = set()
        has_isbn = False
        has_work = False
        for item in items:
            item_exact, item_prefix = book_row_exact_and_prefix_match_keys(item)
            for key in item_exact:
                exact_keys_set.add(key)
                any_keys_set.add(key)
                by_exact.setdefault(key, []).append(item)
                by_any.setdefault(key, []).append(item)
                if len(key) == 2:
                    if key[0] == "isbn":
                        has_isbn = True
                    author_first_tokens.add(key[0])
                elif len(key) == 3 and key[0] == "work":
                    has_work = True
            for key in item_prefix:
                any_keys_set.add(key)
                by_any.setdefault(key, []).append(item)
                if len(key) == 2:
                    author_first_tokens.add(key[0])
        return cls(
            exact_match_keys=frozenset(exact_keys_set),
            any_match_keys=frozenset(any_keys_set),
            rows_by_exact_key={key: tuple(rows) for key, rows in by_exact.items()},
            rows_by_any_key={key: tuple(rows) for key, rows in by_any.items()},
            indexed_author_keys=frozenset(author_first_tokens),
            has_isbn_keys=has_isbn,
            has_work_keys=has_work,
        )

    def __bool__(self) -> bool:
        return bool(self.any_match_keys)

    def _filtered_query_keys(
        self, item
    ) -> tuple[set[tuple[str, ...]], set[tuple[str, ...]]]:
        author = _row_value(item, "author")
        additional_authors = _row_value(item, "additional_authors")
        exact_authors, prefix_authors = _emitted_author_sets(
            author, additional_authors
        )
        if self.indexed_author_keys is not None:
            exact_authors = exact_authors & self.indexed_author_keys
            prefix_authors = prefix_authors & self.indexed_author_keys
        query_exact: set[tuple[str, ...]] = set()
        query_prefix: set[tuple[str, ...]] = set()
        if exact_authors or prefix_authors:
            exact_titles, prefix_titles = _split_title_match_fields(
                _row_value(item, "title")
            )
            if exact_authors and exact_titles:
                query_exact.update(
                    (author_key, title_key)
                    for author_key in exact_authors
                    for title_key in exact_titles
                )
            if prefix_authors and prefix_titles:
                query_prefix.update(
                    (author_key, title_key)
                    for author_key in prefix_authors
                    for title_key in prefix_titles
                )
        if self.has_isbn_keys:
            query_exact.update(_isbn_match_keys(item))
        if self.has_work_keys:
            query_exact.update(_work_match_keys(item))
        if query_prefix and query_exact:
            query_prefix -= query_exact
        return query_exact, query_prefix

    def matches(self, item) -> bool:
        """Return whether ``item`` matches any indexed row asymmetrically."""

        if _IMPORT_WORKER_YIELD_HOOK is not None:
            _IMPORT_WORKER_YIELD_HOOK()
        if not self.any_match_keys:
            return False
        query_exact, query_prefix = self._filtered_query_keys(item)
        return bool(
            (query_exact & self.any_match_keys)
            or (query_prefix & self.exact_match_keys)
        )

    def matching_rows(self, item) -> list[object]:
        """Return deduplicated indexed rows matching ``item`` in insertion order."""

        if _IMPORT_WORKER_YIELD_HOOK is not None:
            _IMPORT_WORKER_YIELD_HOOK()
        if not self.any_match_keys:
            return []
        query_exact, query_prefix = self._filtered_query_keys(item)
        if not query_exact and not query_prefix:
            return []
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


def book_identity_match_index(items) -> set[tuple[str, ...]]:
    """Build a lookup index for a collection of title/author rows."""

    index: set[tuple[str, ...]] = set()
    for item in items:
        index.update(book_row_identity_match_keys(item))
    return index


@dataclass(frozen=True, slots=True)
class ReadIdentityIndex:
    """Indexed read identities for filtering provider-discovered candidates.

    Known authors use the same title/author aliases, provider-scoped work IDs,
    and validated ISBN keys as serving eligibility. Because ``reads`` stores a
    Goodreads CSV ``additional_authors`` column while ``candidates`` stores only
    ``author``, secondary-author matching via ``additional_authors`` is
    read-side asymmetric unless co-authors also appear in ``candidates.author``
    or the rows share an ISBN or verified work ID. A title-only fallback is
    retained when either side has no author or the exact ``Unknown author``
    placeholder, where the available history or provider identity cannot
    support a safer comparison.
    """

    match_keys: frozenset[tuple[str, ...]]
    title_keys: frozenset[str]
    unknown_author_title_keys: frozenset[str]
    exact_match_keys: frozenset[tuple[str, ...]] = frozenset()
    exact_title_keys: frozenset[str] = frozenset()
    unknown_author_exact_title_keys: frozenset[str] = frozenset()

    @classmethod
    def from_reads(cls, reads) -> "ReadIdentityIndex":
        rows = list(reads)
        all_match_keys: set[tuple[str, ...]] = set()
        exact_match_keys: set[tuple[str, ...]] = set()
        all_title_keys: set[str] = set()
        exact_title_keys: set[str] = set()
        unknown_all_titles: set[str] = set()
        unknown_exact_titles: set[str] = set()
        for read in rows:
            read_exact, read_prefix = book_row_exact_and_prefix_match_keys(read)
            exact_match_keys.update(read_exact)
            all_match_keys.update(read_exact)
            all_match_keys.update(read_prefix)
            exact_titles, prefix_titles = _split_title_match_fields(
                _row_value(read, "title")
            )
            exact_title_keys.update(exact_titles)
            all_title_keys.update(exact_titles)
            all_title_keys.update(prefix_titles)
            if _is_unknown_author_row(read):
                unknown_exact_titles.update(exact_titles)
                unknown_all_titles.update(exact_titles)
                unknown_all_titles.update(prefix_titles)
        return cls(
            match_keys=frozenset(all_match_keys),
            title_keys=frozenset(all_title_keys),
            unknown_author_title_keys=frozenset(unknown_all_titles),
            exact_match_keys=frozenset(exact_match_keys),
            exact_title_keys=frozenset(exact_title_keys),
            unknown_author_exact_title_keys=frozenset(unknown_exact_titles),
        )

    def matches(
        self,
        candidate,
        *,
        candidate_keys: tuple[set[tuple[str, ...]], set[tuple[str, ...]]] | None = None,
    ) -> bool:
        """Return whether a provider result identifies a known read."""

        cand_exact, cand_prefix = (
            book_row_exact_and_prefix_match_keys(candidate)
            if candidate_keys is None
            else candidate_keys
        )
        if (cand_exact & self.match_keys) or (cand_prefix & self.exact_match_keys):
            return True
        cand_exact_titles, cand_prefix_titles = _split_title_match_fields(
            _row_value(candidate, "title")
        )
        if _is_unknown_author_row(candidate):
            return bool(
                not self.title_keys.isdisjoint(cand_exact_titles)
                or not self.exact_title_keys.isdisjoint(cand_prefix_titles)
            )
        if book_row_author_identity_keys(candidate):
            return bool(
                not self.unknown_author_title_keys.isdisjoint(cand_exact_titles)
                or not self.unknown_author_exact_title_keys.isdisjoint(
                    cand_prefix_titles
                )
            )
        return False


def book_identity(title: object, author: object) -> str:
    """Return a conservative, deterministic title/author identity."""

    return f"{book_catalog_title_identity_key(title)}\x1f{_canonical_author(author)}"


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
    left_authors = book_author_identity_keys(left_author)
    right_authors = book_author_identity_keys(right_author)
    if not left_authors or not right_authors or not (left_authors & right_authors):
        return False
    left_exact, left_prefix = _split_title_match_fields(left_title)
    right_exact, right_prefix = _split_title_match_fields(right_title)
    right_exact_set = set(right_exact)
    if not right_exact_set.isdisjoint(left_exact):
        return True
    if left_authors == right_authors:
        return bool(
            not set(right_prefix).isdisjoint(left_exact)
            or not right_exact_set.isdisjoint(left_prefix)
        )
    return False
