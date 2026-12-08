"""Shared catalog language, title, and derivative-edition guards.

This module is intentionally a dependency-free leaf beside ``identity.py`` so
``covers.py``, ``quality.py``, and ``ingestion.py`` can enforce one consistent
set of catalog guards without circular imports.
"""

from __future__ import annotations

import re
import unicodedata


_SERIES_WORD_NUMBER = (
    r"(?:one|two|three|four|five|six|seven|eight|nine|ten|"
    r"eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|"
    r"twenty(?:\s*-\s*(?:one|two|three|four|five|six|seven|eight|nine))?|"
    r"first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|"
    r"i{1,3}|iv|vi{0,3}|ix|x)"
)
_SERIES_NUMBER = rf"(?:\d+(?:\.\d+)?|{_SERIES_WORD_NUMBER})"

_DERIVATIVE_CATEGORY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "summary",
        re.compile(
            r"\b(?:summar(?:y|ies)|cliff\s*notes|cliffs\s*notes|spark\s*notes|"
            r"instaread|blinkist|supersummary|bookcaps|quickread|key\s+takeaways)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "study_guide",
        re.compile(
            r"\b(?:study\s+guides?|study\s+aids?|student\s+guides?|teacher'?s?\s+guides?|"
            r"reading\s+guides?|reader'?s?\s+guides?|discussion\s+guides?|book\s+club\s+guides?|"
            r"literature\s+guides?|book\s+notes|study\s+notes)\b"
            r"|\b(?:summary|review)\s+(?:and|&)\s+analysis\b"
            r"|\b(?:detailed|critical|comprehensive|character)\s+analysis\b"
            r"|\([^()]*\b(?:analysis|study|discussion\s+questions)\b[^()]*\)",
            re.IGNORECASE,
        ),
    ),
    (
        "workbook",
        re.compile(r"\b(?:workbooks?|exercise\s+books?)\b", re.IGNORECASE),
    ),
    (
        "companion",
        re.compile(
            r"\b(?:companions?|unofficial\s+guides?|unauthorized\s+(?:guide|companion|biography)|"
            r"trivia\s+(?:and|&|book|guide|questions))\b",
            re.IGNORECASE,
        ),
    ),
    (
        "box_set",
        re.compile(
            rf"\b(?:box\s*sets?|boxed\s+sets?|omnibus(?:es)?|complete\s+(?:collection|series|trilogy|duology|quartet|saga)|"
            rf"[2-9]\s*-?\s*in\s*-?\s*1|(?:two|three|four)\s+in\s+one)\b"
            rf"|\b\d+\s*-?\s*(?:book|volume|vol\.?)\s+(?:set|bundle|collection|pack)\b"
            rf"|\b(?:book|series|trilogy|duology|saga)\s+bundles?\b"
            rf"|\b(?:books|volumes|vols\.?)\s+{_SERIES_NUMBER}\s*(?:-|–|—|to|through)\s*{_SERIES_NUMBER}\b"
            rf"|#\s*\d+\s*(?:-|–|—)\s*\d+\b",
            re.IGNORECASE,
        ),
    ),
)

_FOREIGN_TITLE_LANGUAGE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (lang, re.compile(pattern, re.IGNORECASE))
    for lang, pattern in (
        ("es", r"\b(?:spanish\s+(?:edition|language|version)|edici[oó]n\s+en\s+espa[nñ]ol|versi[oó]n\s+en\s+espa[nñ]ol|en\s+espa[nñ]ol|in\s+spanish)\b|[\(\[\-–—:]\s*(?:spanish|espa[nñ]ol)\s*[\)\]]?\s*$"),
        ("fr", r"\b(?:french\s+(?:edition|language|version)|[eé]dition\s+fran[cç]aise|version\s+fran[cç]aise|en\s+fran[cç]ais|in\s+french)\b|[\(\[\-–—:]\s*(?:french|fran[cç]ais)\s*[\)\]]?\s*$"),
        ("de", r"\b(?:german\s+(?:edition|language|version)|deutsche\s+ausgabe|auf\s+deutsch|in\s+german)\b|[\(\[\-–—:]\s*(?:german|deutsch)\s*[\)\]]?\s*$"),
        ("it", r"\b(?:italian\s+(?:edition|language|version)|edizione\s+italiana|in\s+italian)\b|[\(\[\-–—:]\s*(?:italian|italiano)\s*[\)\]]?\s*$"),
        ("pt", r"\b(?:portuguese\s+(?:edition|language|version)|edi[cç][aã]o\s+em\s+portugu[eê]s|in\s+portuguese)\b|[\(\[\-–—:]\s*(?:portuguese|portugu[eê]s)\s*[\)\]]?\s*$"),
        ("ru", r"\b(?:russian\s+(?:edition|language|version)|in\s+russian)\b|[\(\[\-–—:]\s*russian\s*[\)\]]?\s*$"),
        ("ja", r"\b(?:japanese\s+(?:edition|language|version)|in\s+japanese)\b|[\(\[\-–—:]\s*japanese\s*[\)\]]?\s*$"),
        ("zh", r"\b(?:chinese\s+(?:edition|language|version)|in\s+chinese)\b|[\(\[\-–—:]\s*chinese\s*[\)\]]?\s*$"),
        ("ko", r"\b(?:korean\s+(?:edition|language|version)|in\s+korean)\b|[\(\[\-–—:]\s*korean\s*[\)\]]?\s*$"),
        ("nl", r"\b(?:dutch\s+(?:edition|language|version)|nederlandse\s+editie|in\s+dutch)\b|[\(\[\-–—:]\s*(?:dutch|nederlands)\s*[\)\]]?\s*$"),
        ("pl", r"\b(?:polish\s+(?:edition|language|version)|wydanie\s+polskie|in\s+polish)\b|[\(\[\-–—:]\s*(?:polish|polski)\s*[\)\]]?\s*$"),
        ("sv", r"\b(?:swedish\s+(?:edition|language|version)|svensk\s+utg[aå]va|in\s+swedish)\b|[\(\[\-–—:]\s*(?:swedish|svenska)\s*[\)\]]?\s*$"),
        ("tr", r"\b(?:turkish\s+(?:edition|language|version)|t[uü]rk[cç]e\s+bask[iı]|in\s+turkish)\b|[\(\[\-–—:]\s*(?:turkish|t[uü]rk[cç]e)\s*[\)\]]?\s*$"),
        ("ar", r"\b(?:arabic\s+(?:edition|language|version)|in\s+arabic)\b|[\(\[\-–—:]\s*arabic\s*[\)\]]?\s*$"),
        ("he", r"\b(?:hebrew\s+(?:edition|language|version)|in\s+hebrew)\b|[\(\[\-–—:]\s*hebrew\s*[\)\]]?\s*$"),
        ("foreign", r"\b(?:foreign|translated)\s+(?:language\s+)?edition\b"),
    )
)

_LANGUAGE_CODE_ALIASES: dict[str, str] = {
    alias: canonical
    for canonical, aliases in (
        ("en", ("en", "eng", "english")),
        ("es", ("es", "spa", "spanish")),
        ("fr", ("fr", "fre", "fra", "french")),
        ("de", ("de", "ger", "deu", "german")),
        ("it", ("it", "ita", "italian")),
        ("pt", ("pt", "por", "portuguese")),
        ("ru", ("ru", "rus", "russian")),
        ("ja", ("ja", "jpn", "japanese")),
        ("zh", ("zh", "chi", "zho", "chinese")),
        ("ko", ("ko", "kor", "korean")),
        ("nl", ("nl", "dut", "nld", "dutch")),
        ("pl", ("pl", "pol", "polish")),
        ("sv", ("sv", "swe", "swedish")),
        ("tr", ("tr", "tur", "turkish")),
        ("ar", ("ar", "ara", "arabic")),
        ("he", ("he", "heb", "hebrew")),
        ("cs", ("cs", "cze", "ces")),
        ("el", ("el", "gre", "ell")),
        ("hu", ("hu", "hun")),
        ("ro", ("ro", "rum", "ron")),
        ("uk", ("uk", "ukr")),
        ("ca", ("ca", "cat")),
        ("id", ("id", "ind")),
        ("vi", ("vi", "vie")),
        ("th", ("th", "tha")),
        ("hi", ("hi", "hin")),
    )
    for alias in aliases
}

_IGNORED_LANGUAGE_CODES = {"", "und", "mul", "zxx", "mis", "unknown", "none", "null"}

_DERIVATIVE_SUBJECT_PATTERN = re.compile(
    r"^(?:study\s+aids?(?:\s*/.*)?|book\s+notes|cliff\s*notes|cliffs\s*notes|spark\s*notes)$",
    re.IGNORECASE,
)

_ONLY_DERIVATIVE_SUBJECT_PATTERN = re.compile(
    r"^(?:study\s+guides?|workbooks?|summaries)$",
    re.IGNORECASE,
)


def _non_latin_scripts(value: object) -> set[str]:
    scripts: set[str] = set()
    for char in unicodedata.normalize("NFKC", str(value or "")):
        if not char.isalpha():
            continue
        code = ord(char)
        if 0x0400 <= code <= 0x052F:
            scripts.add("cyrillic")
        elif (
            0x3040 <= code <= 0x30FF
            or 0x3400 <= code <= 0x4DBF
            or 0x4E00 <= code <= 0x9FFF
        ):
            scripts.add("cjk")
        elif 0xAC00 <= code <= 0xD7AF or 0x1100 <= code <= 0x11FF:
            scripts.add("hangul")
        elif 0x0600 <= code <= 0x06FF or 0x0750 <= code <= 0x077F:
            scripts.add("arabic")
        elif 0x0590 <= code <= 0x05FF:
            scripts.add("hebrew")
        elif 0x0900 <= code <= 0x097F:
            scripts.add("devanagari")
        elif 0x0E00 <= code <= 0x0E7F:
            scripts.add("thai")
        elif 0x0370 <= code <= 0x03FF:
            scripts.add("greek")
    return scripts


def catalog_edition_markers(title: object) -> tuple[set[str], set[str]]:
    raw = unicodedata.normalize("NFKC", str(title or "")).strip()
    if not raw:
        return set(), set()
    derivatives = {
        category
        for category, pattern in _DERIVATIVE_CATEGORY_PATTERNS
        if pattern.search(raw)
    }
    foreign_languages = {
        lang
        for lang, pattern in _FOREIGN_TITLE_LANGUAGE_PATTERNS
        if pattern.search(raw)
    }
    return derivatives, foreign_languages


def catalog_title_allowed(requested_title: object, catalog_title: object) -> bool:
    req_deriv, req_langs = catalog_edition_markers(requested_title)
    cat_deriv, cat_langs = catalog_edition_markers(catalog_title)
    if req_deriv != cat_deriv:
        return False
    if cat_langs - req_langs:
        return False
    if _non_latin_scripts(catalog_title) - _non_latin_scripts(requested_title):
        return False
    return True


def catalog_derivative_subjects_conflict(requested_title: object, raw_subjects: object) -> bool:
    req_deriv, _ = catalog_edition_markers(requested_title)
    if req_deriv & {"summary", "study_guide", "workbook", "companion"}:
        return False
    if isinstance(raw_subjects, str):
        items: list[object] = [raw_subjects]
    elif isinstance(raw_subjects, (list, tuple, set)):
        items = list(raw_subjects)
    else:
        return False
    cleaned: list[str] = []
    for item in items:
        if isinstance(item, dict):
            item = item.get("name") or item.get("subject") or item.get("value") or item.get("text") or ""
        text = " ".join(unicodedata.normalize("NFKC", str(item or "")).split()).strip()
        if text:
            cleaned.append(text)
    if not cleaned:
        return False
    if any(_DERIVATIVE_SUBJECT_PATTERN.match(subject) for subject in cleaned):
        return True
    return all(
        _DERIVATIVE_SUBJECT_PATTERN.match(subject) or _ONLY_DERIVATIVE_SUBJECT_PATTERN.match(subject)
        for subject in cleaned
    )


def catalog_language_codes(catalog_languages: object) -> set[str]:
    codes: set[str] = set()

    def collect(value: object) -> None:
        if value is None:
            return
        if isinstance(value, dict):
            for key in ("key", "code", "language", "value"):
                if value.get(key):
                    collect(value[key])
            return
        if isinstance(value, (list, tuple, set)):
            for item in value:
                collect(item)
            return
        raw = unicodedata.normalize("NFKC", str(value)).strip()
        if not raw:
            return
        for token in re.split(r"[\s,;|]+", raw):
            cleaned = token.strip().casefold()
            if cleaned.startswith("/languages/"):
                cleaned = cleaned[len("/languages/") :]
            cleaned = cleaned.strip("/").replace("_", "-")
            primary = cleaned.split("-", 1)[0]
            if primary in _IGNORED_LANGUAGE_CODES:
                continue
            codes.add(_LANGUAGE_CODE_ALIASES.get(primary, primary))

    collect(catalog_languages)
    return codes


def catalog_language_allowed(requested_title: object, catalog_languages: object) -> bool:
    codes = catalog_language_codes(catalog_languages)
    if not codes:
        return True
    _req_deriv, req_langs = catalog_edition_markers(requested_title)
    specific_langs = req_langs - {"foreign"}
    if specific_langs:
        return bool(codes & specific_langs)
    if "foreign" in req_langs:
        return bool(codes - {"en"})
    if _non_latin_scripts(requested_title):
        return True
    return "en" in codes
