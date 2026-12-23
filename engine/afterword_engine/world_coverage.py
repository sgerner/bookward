"""Shared zero-dependency original language, country, and world region helpers."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

MAX_ORIGINAL_LANGUAGE_LENGTH = 80
MAX_COUNTRY_LENGTH = 100

WORLD_REGIONS: tuple[str, ...] = (
    "Africa",
    "Asia",
    "Europe",
    "North America",
    "Oceania",
    "South America",
)

ORIGINAL_LANGUAGE_TYPE_ERROR = "original_language must be a string or null."
ORIGINAL_LANGUAGE_LENGTH_ERROR = (
    f"original_language must be {MAX_ORIGINAL_LANGUAGE_LENGTH} characters or fewer."
)
COUNTRY_TYPE_ERROR = "country must be a string or null."
COUNTRY_LENGTH_ERROR = f"country must be {MAX_COUNTRY_LENGTH} characters or fewer."

CSV_ORIGINAL_LANGUAGE_HEADERS: tuple[str, ...] = (
    "original language",
    "original_language",
    "orig language",
    "orig_language",
    "language",
)
CSV_COUNTRY_HEADERS: tuple[str, ...] = (
    "country",
    "author country",
    "setting country",
    "country of origin",
    "origin country",
)

_IGNORED_LANGUAGE_VALUES = frozenset(
    {"", "und", "mul", "zxx", "mis", "unknown", "none", "null", "n/a", "na"}
)

_IGNORED_COUNTRY_VALUES = frozenset({"", "unknown", "none", "null", "n/a", "na"})

_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

_LANGUAGE_CANONICAL_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("English", ("en", "eng", "english")),
    ("Spanish", ("es", "spa", "spanish", "espanol", "español", "castilian")),
    ("French", ("fr", "fre", "fra", "french", "francais", "français")),
    ("German", ("de", "ger", "deu", "german", "deutsch")),
    ("Italian", ("it", "ita", "italian", "italiano")),
    ("Portuguese", ("pt", "por", "portuguese", "portugues", "português")),
    ("Russian", ("ru", "rus", "russian")),
    ("Japanese", ("ja", "jpn", "japanese")),
    ("Chinese", ("zh", "chi", "zho", "chinese", "mandarin", "cantonese")),
    ("Korean", ("ko", "kor", "korean")),
    ("Dutch", ("nl", "dut", "nld", "dutch", "flemish")),
    ("Polish", ("pl", "pol", "polish")),
    ("Swedish", ("sv", "swe", "swedish")),
    ("Turkish", ("tr", "tur", "turkish")),
    ("Arabic", ("ar", "ara", "arabic")),
    ("Hebrew", ("he", "heb", "iw", "hebrew")),
    ("Czech", ("cs", "cze", "ces", "czech")),
    ("Greek", ("el", "gre", "ell", "greek", "modern greek")),
    ("Ancient Greek", ("grc", "ancient greek")),
    ("Hungarian", ("hu", "hun", "hungarian")),
    ("Romanian", ("ro", "rum", "ron", "romanian")),
    ("Ukrainian", ("uk", "ukr", "ukrainian")),
    ("Catalan", ("ca", "cat", "catalan")),
    ("Indonesian", ("id", "ind", "indonesian")),
    ("Vietnamese", ("vi", "vie", "vietnamese")),
    ("Thai", ("th", "tha", "thai")),
    ("Hindi", ("hi", "hin", "hindi")),
    ("Norwegian", ("no", "nor", "nob", "nno", "norwegian", "bokmal", "nynorsk")),
    ("Danish", ("da", "dan", "danish")),
    ("Finnish", ("fi", "fin", "finnish")),
    ("Icelandic", ("is", "ice", "isl", "icelandic")),
    ("Persian", ("fa", "per", "fas", "persian", "farsi")),
    ("Bengali", ("bn", "ben", "bengali", "bangla")),
    ("Urdu", ("ur", "urd", "urdu")),
    ("Tamil", ("ta", "tam", "tamil")),
    ("Malayalam", ("ml", "mal", "malayalam")),
    ("Marathi", ("mr", "mar", "marathi")),
    ("Telugu", ("te", "tel", "telugu")),
    ("Punjabi", ("pa", "pan", "punjabi")),
    ("Swahili", ("sw", "swa", "swahili")),
    ("Afrikaans", ("af", "afr", "afrikaans")),
    ("Amharic", ("am", "amh", "amharic")),
    ("Yoruba", ("yo", "yor", "yoruba")),
    ("Irish", ("ga", "gle", "irish", "irish gaelic")),
    ("Welsh", ("cy", "wel", "cym", "welsh")),
    ("Scottish Gaelic", ("gd", "gla", "scottish gaelic")),
    ("Slovak", ("sk", "slo", "slk", "slovak")),
    ("Bulgarian", ("bg", "bul", "bulgarian")),
    ("Croatian", ("hr", "hrv", "croatian")),
    ("Serbian", ("sr", "srp", "serbian")),
    ("Bosnian", ("bs", "bos", "bosnian")),
    ("Slovenian", ("sl", "slv", "slovenian", "slovene")),
    ("Lithuanian", ("lt", "lit", "lithuanian")),
    ("Latvian", ("lv", "lav", "latvian")),
    ("Estonian", ("et", "est", "estonian")),
    ("Georgian", ("ka", "geo", "kat", "georgian")),
    ("Armenian", ("hy", "arm", "hye", "armenian")),
    ("Malay", ("ms", "may", "msa", "malay")),
    ("Tagalog", ("tl", "tgl", "tagalog", "filipino", "fil")),
    ("Yiddish", ("yi", "yid", "yiddish")),
    ("Latin", ("la", "lat", "latin")),
    ("Albanian", ("sq", "alb", "sqi", "albanian")),
    ("Basque", ("eu", "baq", "eus", "basque")),
    ("Galician", ("gl", "glg", "galician")),
    ("Macedonian", ("mk", "mac", "mkd", "macedonian")),
    ("Belarusian", ("be", "bel", "belarusian")),
    ("Mongolian", ("mn", "mon", "mongolian")),
    ("Burmese", ("my", "bur", "mya", "burmese")),
    ("Khmer", ("km", "khm", "khmer")),
    ("Nepali", ("ne", "nep", "nepali")),
    ("Sinhala", ("si", "sin", "sinhala")),
    ("Kazakh", ("kk", "kaz", "kazakh")),
    ("Uzbek", ("uz", "uzb", "uzbek")),
    ("Azerbaijani", ("az", "aze", "azerbaijani")),
    ("Kurdish", ("ku", "kur", "kurdish")),
    ("Somali", ("so", "som", "somali")),
    ("Zulu", ("zu", "zul", "zulu")),
    ("Maori", ("mi", "mao", "mri", "maori", "māori")),
)

_LANGUAGE_ALIASES: dict[str, str] = {
    alias: canonical
    for canonical, aliases in _LANGUAGE_CANONICAL_GROUPS
    for alias in aliases
}

# Canonical country name -> broad world region
COUNTRY_TO_REGION: dict[str, str] = {
    # Africa
    "Algeria": "Africa",
    "Angola": "Africa",
    "Benin": "Africa",
    "Botswana": "Africa",
    "Burkina Faso": "Africa",
    "Burundi": "Africa",
    "Cabo Verde": "Africa",
    "Cameroon": "Africa",
    "Central African Republic": "Africa",
    "Chad": "Africa",
    "Comoros": "Africa",
    "Democratic Republic of the Congo": "Africa",
    "Republic of the Congo": "Africa",
    "Cote d'Ivoire": "Africa",
    "Djibouti": "Africa",
    "Egypt": "Africa",
    "Equatorial Guinea": "Africa",
    "Eritrea": "Africa",
    "Eswatini": "Africa",
    "Ethiopia": "Africa",
    "Gabon": "Africa",
    "Gambia": "Africa",
    "Ghana": "Africa",
    "Guinea": "Africa",
    "Guinea-Bissau": "Africa",
    "Kenya": "Africa",
    "Lesotho": "Africa",
    "Liberia": "Africa",
    "Libya": "Africa",
    "Madagascar": "Africa",
    "Malawi": "Africa",
    "Mali": "Africa",
    "Mauritania": "Africa",
    "Mauritius": "Africa",
    "Morocco": "Africa",
    "Mozambique": "Africa",
    "Namibia": "Africa",
    "Niger": "Africa",
    "Nigeria": "Africa",
    "Rwanda": "Africa",
    "Sao Tome and Principe": "Africa",
    "Senegal": "Africa",
    "Seychelles": "Africa",
    "Sierra Leone": "Africa",
    "Somalia": "Africa",
    "South Africa": "Africa",
    "South Sudan": "Africa",
    "Sudan": "Africa",
    "Tanzania": "Africa",
    "Togo": "Africa",
    "Tunisia": "Africa",
    "Uganda": "Africa",
    "Zambia": "Africa",
    "Zimbabwe": "Africa",
    # Asia
    "Afghanistan": "Asia",
    "Armenia": "Asia",
    "Azerbaijan": "Asia",
    "Bahrain": "Asia",
    "Bangladesh": "Asia",
    "Bhutan": "Asia",
    "Brunei": "Asia",
    "Cambodia": "Asia",
    "China": "Asia",
    "Cyprus": "Asia",
    "Georgia": "Asia",
    "Hong Kong": "Asia",
    "India": "Asia",
    "Indonesia": "Asia",
    "Iran": "Asia",
    "Iraq": "Asia",
    "Israel": "Asia",
    "Japan": "Asia",
    "Jordan": "Asia",
    "Kazakhstan": "Asia",
    "Kuwait": "Asia",
    "Kyrgyzstan": "Asia",
    "Laos": "Asia",
    "Lebanon": "Asia",
    "Macau": "Asia",
    "Malaysia": "Asia",
    "Maldives": "Asia",
    "Mongolia": "Asia",
    "Myanmar": "Asia",
    "Nepal": "Asia",
    "North Korea": "Asia",
    "Oman": "Asia",
    "Pakistan": "Asia",
    "Palestine": "Asia",
    "Philippines": "Asia",
    "Qatar": "Asia",
    "Saudi Arabia": "Asia",
    "Singapore": "Asia",
    "South Korea": "Asia",
    "Sri Lanka": "Asia",
    "Syria": "Asia",
    "Taiwan": "Asia",
    "Tajikistan": "Asia",
    "Thailand": "Asia",
    "Timor-Leste": "Asia",
    "Turkey": "Asia",
    "Turkmenistan": "Asia",
    "United Arab Emirates": "Asia",
    "Uzbekistan": "Asia",
    "Vietnam": "Asia",
    "Yemen": "Asia",
    # Europe
    "Albania": "Europe",
    "Andorra": "Europe",
    "Austria": "Europe",
    "Belarus": "Europe",
    "Belgium": "Europe",
    "Bosnia and Herzegovina": "Europe",
    "Bulgaria": "Europe",
    "Croatia": "Europe",
    "Czech Republic": "Europe",
    "Denmark": "Europe",
    "Estonia": "Europe",
    "Finland": "Europe",
    "France": "Europe",
    "Germany": "Europe",
    "Greece": "Europe",
    "Hungary": "Europe",
    "Iceland": "Europe",
    "Ireland": "Europe",
    "Italy": "Europe",
    "Kosovo": "Europe",
    "Latvia": "Europe",
    "Liechtenstein": "Europe",
    "Lithuania": "Europe",
    "Luxembourg": "Europe",
    "Malta": "Europe",
    "Moldova": "Europe",
    "Monaco": "Europe",
    "Montenegro": "Europe",
    "Netherlands": "Europe",
    "North Macedonia": "Europe",
    "Norway": "Europe",
    "Poland": "Europe",
    "Portugal": "Europe",
    "Romania": "Europe",
    "Russia": "Europe",
    "San Marino": "Europe",
    "Serbia": "Europe",
    "Slovakia": "Europe",
    "Slovenia": "Europe",
    "Spain": "Europe",
    "Sweden": "Europe",
    "Switzerland": "Europe",
    "Ukraine": "Europe",
    "United Kingdom": "Europe",
    "Vatican City": "Europe",
    # North America
    "Antigua and Barbuda": "North America",
    "Bahamas": "North America",
    "Barbados": "North America",
    "Belize": "North America",
    "Canada": "North America",
    "Costa Rica": "North America",
    "Cuba": "North America",
    "Dominica": "North America",
    "Dominican Republic": "North America",
    "El Salvador": "North America",
    "Grenada": "North America",
    "Guatemala": "North America",
    "Haiti": "North America",
    "Honduras": "North America",
    "Jamaica": "North America",
    "Mexico": "North America",
    "Nicaragua": "North America",
    "Panama": "North America",
    "Puerto Rico": "North America",
    "Saint Kitts and Nevis": "North America",
    "Saint Lucia": "North America",
    "Saint Vincent and the Grenadines": "North America",
    "Trinidad and Tobago": "North America",
    "United States": "North America",
    # Oceania
    "Australia": "Oceania",
    "Fiji": "Oceania",
    "Kiribati": "Oceania",
    "Marshall Islands": "Oceania",
    "Micronesia": "Oceania",
    "Nauru": "Oceania",
    "New Zealand": "Oceania",
    "Palau": "Oceania",
    "Papua New Guinea": "Oceania",
    "Samoa": "Oceania",
    "Solomon Islands": "Oceania",
    "Tonga": "Oceania",
    "Tuvalu": "Oceania",
    "Vanuatu": "Oceania",
    # South America
    "Argentina": "South America",
    "Bolivia": "South America",
    "Brazil": "South America",
    "Chile": "South America",
    "Colombia": "South America",
    "Ecuador": "South America",
    "Guyana": "South America",
    "Paraguay": "South America",
    "Peru": "South America",
    "Suriname": "South America",
    "Uruguay": "South America",
    "Venezuela": "South America",
}

_COUNTRY_ALIASES: dict[str, str] = {
    **{name.casefold(): name for name in COUNTRY_TO_REGION},
    # Common abbreviations, ISO-2/ISO-3 codes, and alternate names
    "us": "United States",
    "u.s.": "United States",
    "u.s.a.": "United States",
    "usa": "United States",
    "united states of america": "United States",
    "america": "United States",
    "uk": "United Kingdom",
    "u.k.": "United Kingdom",
    "gb": "United Kingdom",
    "gbr": "United Kingdom",
    "great britain": "United Kingdom",
    "britain": "United Kingdom",
    "england": "United Kingdom",
    "scotland": "United Kingdom",
    "wales": "United Kingdom",
    "northern ireland": "United Kingdom",
    "ca": "Canada",
    "can": "Canada",
    "mx": "Mexico",
    "mex": "Mexico",
    "jp": "Japan",
    "jpn": "Japan",
    "kr": "South Korea",
    "kor": "South Korea",
    "korea": "South Korea",
    "republic of korea": "South Korea",
    "kp": "North Korea",
    "prk": "North Korea",
    "cn": "China",
    "chn": "China",
    "prc": "China",
    "tw": "Taiwan",
    "twn": "Taiwan",
    "hk": "Hong Kong",
    "hkg": "Hong Kong",
    "in": "India",
    "ind": "India",
    "fr": "France",
    "fra": "France",
    "de": "Germany",
    "deu": "Germany",
    "es": "Spain",
    "esp": "Spain",
    "it": "Italy",
    "ita": "Italy",
    "pt": "Portugal",
    "prt": "Portugal",
    "nl": "Netherlands",
    "nld": "Netherlands",
    "the netherlands": "Netherlands",
    "holland": "Netherlands",
    "be": "Belgium",
    "bel": "Belgium",
    "ch": "Switzerland",
    "che": "Switzerland",
    "at": "Austria",
    "aut": "Austria",
    "se": "Sweden",
    "swe": "Sweden",
    "no": "Norway",
    "nor": "Norway",
    "dk": "Denmark",
    "dnk": "Denmark",
    "fi": "Finland",
    "fin": "Finland",
    "is": "Iceland",
    "isl": "Iceland",
    "ie": "Ireland",
    "irl": "Ireland",
    "pl": "Poland",
    "pol": "Poland",
    "cz": "Czech Republic",
    "cze": "Czech Republic",
    "czechia": "Czech Republic",
    "ru": "Russia",
    "rus": "Russia",
    "russian federation": "Russia",
    "ua": "Ukraine",
    "ukr": "Ukraine",
    "gr": "Greece",
    "grc": "Greece",
    "hu": "Hungary",
    "hun": "Hungary",
    "ro": "Romania",
    "rou": "Romania",
    "tr": "Turkey",
    "tur": "Turkey",
    "türkiye": "Turkey",
    "turkiye": "Turkey",
    "ir": "Iran",
    "irn": "Iran",
    "il": "Israel",
    "isr": "Israel",
    "eg": "Egypt",
    "egy": "Egypt",
    "ng": "Nigeria",
    "nga": "Nigeria",
    "za": "South Africa",
    "zaf": "South Africa",
    "ke": "Kenya",
    "ken": "Kenya",
    "gh": "Ghana",
    "gha": "Ghana",
    "et": "Ethiopia",
    "eth": "Ethiopia",
    "ma": "Morocco",
    "mar": "Morocco",
    "au": "Australia",
    "aus": "Australia",
    "nz": "New Zealand",
    "nzl": "New Zealand",
    "br": "Brazil",
    "bra": "Brazil",
    "ar": "Argentina",
    "arg": "Argentina",
    "cl": "Chile",
    "chl": "Chile",
    "co": "Colombia",
    "col": "Colombia",
    "pe": "Peru",
    "per": "Peru",
    "ve": "Venezuela",
    "ven": "Venezuela",
    "uy": "Uruguay",
    "ury": "Uruguay",
    "ec": "Ecuador",
    "ecu": "Ecuador",
    "vn": "Vietnam",
    "vnm": "Vietnam",
    "viet nam": "Vietnam",
    "ph": "Philippines",
    "phl": "Philippines",
    "id": "Indonesia",
    "idn": "Indonesia",
    "th": "Thailand",
    "tha": "Thailand",
    "my": "Malaysia",
    "mys": "Malaysia",
    "sg": "Singapore",
    "sgp": "Singapore",
    "pk": "Pakistan",
    "pak": "Pakistan",
    "bd": "Bangladesh",
    "bgd": "Bangladesh",
    "uae": "United Arab Emirates",
    "u.a.e.": "United Arab Emirates",
    "ivory coast": "Cote d'Ivoire",
    "côte d'ivoire": "Cote d'Ivoire",
    "cape verde": "Cabo Verde",
    "burma": "Myanmar",
    "east timor": "Timor-Leste",
    "swaziland": "Eswatini",
    "drc": "Democratic Republic of the Congo",
    "congo": "Republic of the Congo",
    "macedonia": "North Macedonia",
    "bosnia": "Bosnia and Herzegovina",
}


def _normalized_row_map(row_map: Mapping[str, str]) -> dict[str, str]:
    normalized: dict[str, str] = {}
    for key, value in row_map.items():
        clean_key = " ".join(str(key or "").strip().casefold().split())
        if clean_key and clean_key not in normalized:
            normalized[clean_key] = str(value or "")
    return normalized


def _clean_text(value: str) -> str:
    stripped = _CONTROL_CHAR_RE.sub("", value)
    return " ".join(stripped.strip().split())


def normalize_original_language(value: Any) -> str | None:
    """Leniently normalize an original language name or ISO code."""
    if value is None or isinstance(value, bool):
        return None
    if not isinstance(value, str):
        return None
    cleaned = _clean_text(value)
    if not cleaned:
        return None
    folded = cleaned.casefold()
    if folded in _IGNORED_LANGUAGE_VALUES:
        return None
    if folded in _LANGUAGE_ALIASES:
        return _LANGUAGE_ALIASES[folded]
    # Handle BCP-47 tags like "en-US", "pt-BR", "zh_Hans"
    base_tag = re.split(r"[-_]", folded, maxsplit=1)[0]
    if base_tag and base_tag in _LANGUAGE_ALIASES and ("-" in folded or "_" in folded):
        return _LANGUAGE_ALIASES[base_tag]
    if len(cleaned) > MAX_ORIGINAL_LANGUAGE_LENGTH:
        cleaned = cleaned[:MAX_ORIGINAL_LANGUAGE_LENGTH].rstrip()
    return cleaned or None


def validate_original_language_input(value: Any) -> str | None:
    """Strictly validate API input for original_language (null or blank clears)."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, str):
        raise ValueError(ORIGINAL_LANGUAGE_TYPE_ERROR)
    cleaned = _clean_text(value)
    if not cleaned:
        return None
    if len(cleaned) > MAX_ORIGINAL_LANGUAGE_LENGTH:
        raise ValueError(ORIGINAL_LANGUAGE_LENGTH_ERROR)
    normalized = normalize_original_language(cleaned)
    return normalized


def normalize_country(value: Any) -> str | None:
    """Leniently normalize a country name or common ISO/alias code."""
    if value is None or isinstance(value, bool):
        return None
    if not isinstance(value, str):
        return None
    cleaned = _clean_text(value)
    if not cleaned:
        return None
    folded = cleaned.casefold()
    if folded in _IGNORED_COUNTRY_VALUES:
        return None
    if folded in _COUNTRY_ALIASES:
        return _COUNTRY_ALIASES[folded]
    if len(cleaned) > MAX_COUNTRY_LENGTH:
        cleaned = cleaned[:MAX_COUNTRY_LENGTH].rstrip()
    return cleaned or None


def validate_country_input(value: Any) -> str | None:
    """Strictly validate API input for country (null or blank clears)."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, str):
        raise ValueError(COUNTRY_TYPE_ERROR)
    cleaned = _clean_text(value)
    if not cleaned:
        return None
    if len(cleaned) > MAX_COUNTRY_LENGTH:
        raise ValueError(COUNTRY_LENGTH_ERROR)
    normalized = normalize_country(cleaned)
    return normalized


def country_to_region(country: Any) -> str | None:
    """Map a country name or alias to its broad world region, or None if unmapped."""
    canonical = normalize_country(country)
    if not canonical:
        return None
    return COUNTRY_TO_REGION.get(canonical)


def is_translated_book(
    *,
    translator: Any = None,
    original_language: Any = None,
) -> bool:
    """Return True when a book has a translator credit or a non-English original language."""
    if isinstance(translator, str) and _clean_text(translator):
        return True
    normalized_language = normalize_original_language(original_language)
    if normalized_language and normalized_language.casefold() != "english":
        return True
    return False


def parse_csv_original_language(row_map: Mapping[str, str]) -> str | None:
    """Extract normalized original_language from a CSV row mapping."""
    normalized = _normalized_row_map(row_map)
    for header in CSV_ORIGINAL_LANGUAGE_HEADERS:
        raw = normalized.get(header)
        if raw and raw.strip():
            parsed = normalize_original_language(raw)
            if parsed:
                return parsed
    return None


def parse_csv_country(row_map: Mapping[str, str]) -> str | None:
    """Extract normalized country from a CSV row mapping."""
    normalized = _normalized_row_map(row_map)
    for header in CSV_COUNTRY_HEADERS:
        raw = normalized.get(header)
        if raw and raw.strip():
            parsed = normalize_country(raw)
            if parsed:
                return parsed
    return None
