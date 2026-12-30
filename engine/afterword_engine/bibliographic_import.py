"""Standard-library BibTeX (.bib) and RIS (.ris) parsers for library import."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable
from typing import Any

BIBTEX_SOURCE = "bibtex"
RIS_SOURCE = "ris"
MAX_BIBLIOGRAPHIC_ENTRIES = 20_000
MAX_BIBTEX_VALUE_CHARS = 65_536
MAX_BIBTEX_EXPANDED_CHARS = 20_000_000
MAX_BIBTEX_STRING_DIRECTIVES = MAX_BIBLIOGRAPHIC_ENTRIES

BIBLIOGRAPHIC_IMPORT_HEADERS: list[str] = [
    "title",
    "author",
    "additional_authors",
    "translator",
    "isbn",
    "publication_year",
    "publisher",
    "original_language",
    "tags",
    "notes",
]

_BIBTEX_EXTENSIONS = frozenset({".bib", ".bibtex"})
_RIS_EXTENSIONS = frozenset({".ris"})

_BIBTEX_DIRECTIVE_TYPES = frozenset({"comment", "preamble", "string"})
_BIBTEX_KNOWN_ENTRY_TYPES = frozenset(
    {
        "article",
        "book",
        "booklet",
        "collection",
        "conference",
        "inbook",
        "incollection",
        "inproceedings",
        "manual",
        "mastersthesis",
        "misc",
        "mvbook",
        "mvcollection",
        "mvproceedings",
        "mvreference",
        "online",
        "patent",
        "periodical",
        "phdthesis",
        "proceedings",
        "reference",
        "report",
        "set",
        "suppbook",
        "suppcollection",
        "techreport",
        "thesis",
        "unpublished",
    }
)

_RIS_TAG_LINE_RE = re.compile(r"^([A-Z0-9]{2})  -(?: (.*)|(.*))$")
_RIS_TY_LINE_RE = re.compile(r"^[ \t]*TY  -", re.MULTILINE)
_RIS_SECONDARY_TAG_RE = re.compile(
    r"^[ \t]*(?:ER|TI|T1|ST|AU|A1|A2|PY|Y1|DA|PB|LA|SN|N1|AB|KW|DP|DB)  -",
    re.MULTILINE,
)
_BIBTEX_ENTRY_HEADER_RE = re.compile(
    r"^[ \t]*@([A-Za-z][A-Za-z0-9_-]*)[ \t]*([{(])",
    re.MULTILINE,
)
_YEAR_RE = re.compile(r"\b(\d{4})\b")

_NAME_SUFFIXES = frozenset({"jr", "sr", "ii", "iii", "iv", "v", "phd", "md", "esq"})

_LATEX_COMBINING_ACCENTS: dict[str, str] = {
    "`": "\u0300",
    "'": "\u0301",
    "^": "\u0302",
    '"': "\u0308",
    "~": "\u0303",
    "=": "\u0304",
    ".": "\u0307",
    "u": "\u0306",
    "v": "\u030c",
    "H": "\u030b",
    "c": "\u0327",
    "k": "\u0328",
    "r": "\u030a",
}

_LATEX_LITERAL_ESCAPES: dict[str, str] = {
    "{": "{",
    "}": "}",
    "%": "%",
    "&": "&",
    "$": "$",
    "#": "#",
    "_": "_",
    '"': '"',
    "\\": "\\",
    "~": " ",
}

_LATEX_MACRO_ESCAPES: tuple[tuple[str, str], ...] = (
    ("\\textbackslash{}", "\\"),
    ("\\textasciitilde{}", "~"),
    ("\\textasciicircum{}", "^"),
    ("\\textbackslash ", "\\"),
    ("\\textasciitilde ", "~"),
    ("\\textasciicircum ", "^"),
    ("\\textemdash{}", "\u2014"),
    ("\\textendash{}", "\u2013"),
    ("\\textquoteleft{}", "\u2018"),
    ("\\textquoteright{}", "\u2019"),
    ("\\textquotedblleft{}", "\u201c"),
    ("\\textquotedblright{}", "\u201d"),
)


def _file_extension(filename: str | None) -> str:
    if not filename:
        return ""
    cleaned = filename.strip().lower()
    dot_idx = cleaned.rfind(".")
    return cleaned[dot_idx:] if dot_idx != -1 else ""


def _collapse_whitespace(value: str) -> str:
    return " ".join(value.split())


def _normalize_year(raw: str | None) -> str:
    if not raw:
        return ""
    match = _YEAR_RE.search(raw)
    if not match:
        return ""
    year = int(match.group(1))
    if 1000 <= year <= 2100:
        return str(year)
    return ""


def _flip_last_first_name(raw: str) -> str:
    cleaned = _collapse_whitespace(raw)
    if not cleaned or "," not in cleaned:
        return cleaned[:300]
    parts = [part.strip() for part in cleaned.split(",") if part.strip()]
    if len(parts) == 2:
        if parts[1].rstrip(".").casefold() in _NAME_SUFFIXES:
            return f"{parts[0]}, {parts[1]}"[:300]
        return f"{parts[1]} {parts[0]}"[:300]
    if len(parts) == 3 and parts[2].rstrip(".").casefold() in _NAME_SUFFIXES:
        return f"{parts[1]} {parts[0]}, {parts[2]}"[:300]
    if len(parts) == 3 and parts[1].rstrip(".").casefold() in _NAME_SUFFIXES:
        return f"{parts[2]} {parts[0]}, {parts[1]}"[:300]
    return cleaned[:300]


def _unescape_bibtex_text(raw: str) -> str:
    """Unescape BibTeX/LaTeX escapes and strip protective inner braces in linear time."""
    if not raw:
        return ""
    out: list[str] = []
    n = len(raw)
    i = 0
    while i < n:
        ch = raw[i]
        if ch == "\\":
            matched_macro = False
            for macro, replacement in _LATEX_MACRO_ESCAPES:
                if raw.startswith(macro, i):
                    out.append(replacement)
                    i += len(macro)
                    matched_macro = True
                    break
            if matched_macro:
                continue
            if i + 1 < n:
                nxt = raw[i + 1]
                if nxt in _LATEX_COMBINING_ACCENTS:
                    # Handle \'e, \'{e}, \c{c}, \c c
                    accent = _LATEX_COMBINING_ACCENTS[nxt]
                    j = i + 2
                    if nxt.isalpha():
                        while j < n and raw[j] == " ":
                            j += 1
                    if j < n and raw[j] == "{":
                        end_brace = raw.find("}", j + 1)
                        if end_brace != -1 and end_brace > j + 1:
                            inner = raw[j + 1 : end_brace]
                            if len(inner) == 1:
                                out.append(unicodedata.normalize("NFC", inner + accent))
                                i = end_brace + 1
                                continue
                    elif j < n and raw[j].isalpha():
                        out.append(unicodedata.normalize("NFC", raw[j] + accent))
                        i = j + 1
                        continue
                if nxt in _LATEX_LITERAL_ESCAPES:
                    out.append(_LATEX_LITERAL_ESCAPES[nxt])
                    i += 2
                    continue
            out.append(ch)
            i += 1
            continue
        if ch in "{}":
            i += 1
            continue
        out.append(ch)
        i += 1
    return _collapse_whitespace("".join(out))


def _is_fully_braced(raw: str) -> bool:
    stripped = raw.strip()
    if len(stripped) < 2 or not (stripped.startswith("{") and stripped.endswith("}")):
        return False
    depth = 0
    escaped = False
    for idx, ch in enumerate(stripped):
        if escaped:
            escaped = False
            continue
        if ch == "\\":
            escaped = True
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0 and idx < len(stripped) - 1:
                return False
    return depth == 0


def _split_bibtex_and_names(raw: str) -> list[str]:
    """Split a BibTeX author/translator string on top-level 'and' separators."""
    stripped = raw.strip()
    if not stripped:
        return []
    parts: list[str] = []
    buf: list[str] = []
    depth = 0
    escaped = False
    n = len(stripped)
    i = 0
    while i < n:
        ch = stripped[i]
        if escaped:
            buf.append(ch)
            escaped = False
            i += 1
            continue
        if ch == "\\":
            buf.append(ch)
            escaped = True
            i += 1
            continue
        if ch == "{":
            depth += 1
            buf.append(ch)
            i += 1
            continue
        if ch == "}":
            depth = max(0, depth - 1)
            buf.append(ch)
            i += 1
            continue
        if (
            depth == 0
            and ch.isspace()
            and i + 4 < n
            and stripped[i + 1 : i + 4].lower() == "and"
            and stripped[i + 4].isspace()
        ):
            segment = "".join(buf).strip()
            if segment:
                parts.append(segment)
            buf = []
            i += 4
            while i < n and stripped[i].isspace():
                i += 1
            continue
        buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        parts.append(tail)
    return parts


def _normalize_bibtex_person_list(raw: str) -> list[str]:
    names: list[str] = []
    seen: set[str] = set()
    for segment in _split_bibtex_and_names(raw):
        literal_corporate = _is_fully_braced(segment)
        unescaped = _unescape_bibtex_text(segment)
        if not unescaped:
            continue
        normalized = unescaped[:300] if literal_corporate else _flip_last_first_name(unescaped)
        if not normalized:
            continue
        key = normalized.casefold()
        if key not in seen:
            seen.add(key)
            names.append(normalized)
    return names


def _combine_notes(*values: str) -> str:
    parts: list[str] = []
    for raw in values:
        cleaned = raw.strip()
        if not cleaned:
            continue
        if any(cleaned in existing for existing in parts):
            continue
        parts = [existing for existing in parts if existing not in cleaned]
        parts.append(cleaned)
    return "\n\n".join(parts)


def detect_bibliographic_format(text: str, filename: str | None = None) -> str | None:
    """Detect BibTeX or RIS format from content structure and optional filename."""
    cleaned = text.lstrip("\ufeff")
    ext = _file_extension(filename)

    has_ris_ty = bool(_RIS_TY_LINE_RE.search(cleaned))
    if has_ris_ty and (ext in _RIS_EXTENSIONS or _RIS_SECONDARY_TAG_RE.search(cleaned)):
        return RIS_SOURCE

    has_bibtex_entry = False
    for match in _BIBTEX_ENTRY_HEADER_RE.finditer(cleaned):
        entry_type = match.group(1).lower()
        if entry_type in _BIBTEX_DIRECTIVE_TYPES:
            continue
        if entry_type in _BIBTEX_KNOWN_ENTRY_TYPES or ext in _BIBTEX_EXTENSIONS:
            has_bibtex_entry = True
            break
        # Unknown @type{...}: verify there is a key/comma or field assignment nearby.
        window = cleaned[match.end() : match.end() + 400]
        if "=" in window and "," in window:
            has_bibtex_entry = True
            break
    if has_bibtex_entry:
        return BIBTEX_SOURCE

    return None


def _skip_ws_and_comments(text: str, pos: int) -> int:
    n = len(text)
    while pos < n:
        ch = text[pos]
        if ch.isspace():
            pos += 1
        elif ch == "%":
            nl = text.find("\n", pos)
            pos = n if nl == -1 else nl + 1
        else:
            break
    return pos


class _BibtexExpansionBudget:
    """Shared per-value and aggregate output budget for BibTeX macro/field expansion."""

    __slots__ = ("max_value_chars", "max_expanded_chars", "used_chars")

    def __init__(self, *, max_value_chars: int, max_expanded_chars: int) -> None:
        if max_value_chars < 1:
            raise ValueError("max_value_chars must be positive")
        if max_expanded_chars < 1:
            raise ValueError("max_expanded_chars must be positive")
        self.max_value_chars = max_value_chars
        self.max_expanded_chars = max_expanded_chars
        self.used_chars = 0

    def reserve(self, current_value_len: int, addition_len: int) -> int:
        next_value_len = current_value_len + addition_len
        if next_value_len > self.max_value_chars:
            raise ValueError(
                f"BibTeX value exceeds the {self.max_value_chars:,}-character expansion limit"
            )
        next_total = self.used_chars + addition_len
        if next_total > self.max_expanded_chars:
            raise ValueError(
                f"BibTeX expansion exceeds the {self.max_expanded_chars:,}-character total budget"
            )
        self.used_chars = next_total
        return next_value_len


def _read_braced_value(
    text: str,
    pos: int,
    *,
    budget: _BibtexExpansionBudget,
    current_value_len: int,
) -> tuple[str, int, int]:
    """Read a {...} value starting at the opening '{', checking budget before slicing."""
    n = len(text)
    if pos >= n or text[pos] != "{":
        return "", pos, current_value_len
    pos += 1
    start = pos
    depth = 1
    escaped = False
    while pos < n and depth > 0:
        ch = text[pos]
        if escaped:
            escaped = False
        elif ch == "\\":
            escaped = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                next_len = budget.reserve(current_value_len, pos - start)
                return text[start:pos], pos + 1, next_len
        pos += 1
    next_len = budget.reserve(current_value_len, pos - start)
    return text[start:pos], pos, next_len


def _read_quoted_value(
    text: str,
    pos: int,
    *,
    budget: _BibtexExpansionBudget,
    current_value_len: int,
) -> tuple[str, int, int]:
    """Read a \"...\" value starting at the opening '\"', checking budget before slicing."""
    n = len(text)
    if pos >= n or text[pos] != '"':
        return "", pos, current_value_len
    pos += 1
    start = pos
    depth = 0
    escaped = False
    while pos < n:
        ch = text[pos]
        if escaped:
            escaped = False
        elif ch == "\\":
            escaped = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth = max(0, depth - 1)
        elif ch == '"' and depth == 0:
            next_len = budget.reserve(current_value_len, pos - start)
            return text[start:pos], pos + 1, next_len
        pos += 1
    next_len = budget.reserve(current_value_len, pos - start)
    return text[start:pos], pos, next_len


def _read_bibtex_value_expr(
    text: str,
    pos: int,
    close_delim: str,
    macros: dict[str, str],
    budget: _BibtexExpansionBudget,
    *,
    max_macro_key_len: int = 0,
) -> tuple[str, int]:
    """Read a BibTeX field value expression, enforcing expansion budgets before joining."""
    n = len(text)
    chunks: list[str] = []
    value_len = 0
    while True:
        pos = _skip_ws_and_comments(text, pos)
        if pos >= n or text[pos] in (",", close_delim):
            break
        ch = text[pos]
        if ch == "{":
            chunk, pos, value_len = _read_braced_value(
                text, pos, budget=budget, current_value_len=value_len
            )
            chunks.append(chunk)
        elif ch == '"':
            chunk, pos, value_len = _read_quoted_value(
                text, pos, budget=budget, current_value_len=value_len
            )
            chunks.append(chunk)
        else:
            start = pos
            while pos < n and not text[pos].isspace() and text[pos] not in (",", "#", close_delim):
                pos += 1
            tok_start = start
            tok_end = pos
            while tok_start < tok_end and text[tok_start].isspace():
                tok_start += 1
            while tok_end > tok_start and text[tok_end - 1].isspace():
                tok_end -= 1
            token_len = tok_end - tok_start
            if token_len > 0:
                expanded: str | None = None
                if macros and token_len <= max_macro_key_len:
                    expanded = macros.get(text[tok_start:tok_end].lower())
                if expanded is not None:
                    value_len = budget.reserve(value_len, len(expanded))
                    chunks.append(expanded)
                else:
                    value_len = budget.reserve(value_len, token_len)
                    chunks.append(text[tok_start:tok_end])
        pos = _skip_ws_and_comments(text, pos)
        if pos < n and text[pos] == "#":
            pos += 1
            continue
        break
    if not chunks:
        return "", pos
    if len(chunks) == 1:
        return chunks[0], pos
    return "".join(chunks), pos


def _skip_balanced_block(text: str, pos: int, open_delim: str, close_delim: str) -> int:
    n = len(text)
    if pos >= n or text[pos] != open_delim:
        return pos
    pos += 1
    depth = 1
    escaped = False
    in_quotes = False
    while pos < n and depth > 0:
        ch = text[pos]
        if escaped:
            escaped = False
        elif ch == "\\":
            escaped = True
        elif ch == '"' and depth == 1 and open_delim == "(":
            in_quotes = not in_quotes
        elif not in_quotes:
            if ch == open_delim:
                depth += 1
            elif ch == close_delim:
                depth -= 1
        pos += 1
    return pos


def parse_bibtex_rows(
    text: str,
    *,
    max_entries: int = MAX_BIBLIOGRAPHIC_ENTRIES,
    max_value_chars: int | None = None,
    max_expanded_chars: int | None = None,
    max_string_directives: int | None = None,
    batch_yield: Callable[[], None] | None = None,
) -> tuple[list[str], list[list[str]], list[dict[str, Any]]]:
    """Parse BibTeX entries into normalized import rows and pre-skipped diagnostics."""
    cleaned = text.lstrip("\ufeff")
    n = len(cleaned)
    pos = 0
    macros: dict[str, str] = {}
    max_macro_key_len = 0
    budget = _BibtexExpansionBudget(
        max_value_chars=(
            MAX_BIBTEX_VALUE_CHARS if max_value_chars is None else max_value_chars
        ),
        max_expanded_chars=(
            MAX_BIBTEX_EXPANDED_CHARS
            if max_expanded_chars is None
            else max_expanded_chars
        ),
    )
    string_limit = (
        MAX_BIBTEX_STRING_DIRECTIVES
        if max_string_directives is None
        else max_string_directives
    )
    string_directive_count = 0
    rows: list[list[str]] = []
    pre_skipped: list[dict[str, Any]] = []
    entry_index = 0

    while pos < n:
        pos = _skip_ws_and_comments(cleaned, pos)
        if pos >= n:
            break
        at_idx = cleaned.find("@", pos)
        if at_idx == -1:
            break
        pos = at_idx + 1
        type_start = pos
        while pos < n and (cleaned[pos].isalnum() or cleaned[pos] in ("_", "-")):
            pos += 1
        entry_type = cleaned[type_start:pos].lower()
        pos = _skip_ws_and_comments(cleaned, pos)
        if not entry_type or pos >= n or cleaned[pos] not in ("{", "("):
            continue
        open_delim = cleaned[pos]
        close_delim = "}" if open_delim == "{" else ")"

        if entry_type in {"comment", "preamble"}:
            pos = _skip_balanced_block(cleaned, pos, open_delim, close_delim)
            continue

        if entry_type == "string":
            string_directive_count += 1
            if string_directive_count > string_limit:
                raise ValueError(
                    f"BibTeX exceeds the {string_limit:,} @string directive limit"
                )
            if batch_yield is not None and string_directive_count % 25 == 0:
                batch_yield()
            pos += 1
            pos = _skip_ws_and_comments(cleaned, pos)
            key_start = pos
            while pos < n and cleaned[pos] not in ("=", close_delim) and not cleaned[pos].isspace():
                pos += 1
            macro_key = cleaned[key_start:pos].strip().lower()
            pos = _skip_ws_and_comments(cleaned, pos)
            if pos < n and cleaned[pos] == "=":
                pos += 1
                macro_val, pos = _read_bibtex_value_expr(
                    cleaned,
                    pos,
                    close_delim,
                    macros,
                    budget,
                    max_macro_key_len=max_macro_key_len,
                )
                if macro_key:
                    macros[macro_key] = macro_val
                    if len(macro_key) > max_macro_key_len:
                        max_macro_key_len = len(macro_key)
            while pos < n and cleaned[pos] != close_delim:
                pos += 1
            if pos < n and cleaned[pos] == close_delim:
                pos += 1
            continue

        entry_index += 1
        if entry_index > max_entries:
            raise ValueError("CSV exceeds the 20,000-book limit")
        if batch_yield is not None and entry_index % 25 == 0:
            batch_yield()

        pos += 1  # consume open_delim
        pos = _skip_ws_and_comments(cleaned, pos)

        # Read citation key up to ',' or close_delim (unless first token is already a field '=')
        key_start = pos
        while pos < n and cleaned[pos] not in (",", "=", close_delim):
            pos += 1
        if pos < n and cleaned[pos] == ",":
            cite_key = cleaned[key_start:pos].strip()
            pos += 1
        elif pos < n and cleaned[pos] == "=":
            cite_key = ""
            pos = key_start
        else:
            cite_key = cleaned[key_start:pos].strip()
            if pos < n and cleaned[pos] == close_delim:
                pos += 1
            pre_skipped.append(
                {
                    "row_number": entry_index + 1,
                    "title": (cite_key or "(untitled)")[:200],
                    "reason": "Missing title and author",
                    "raw_value": cite_key[:160],
                }
            )
            continue

        fields: dict[str, str] = {}
        while pos < n:
            pos = _skip_ws_and_comments(cleaned, pos)
            if pos >= n:
                break
            if cleaned[pos] == close_delim:
                pos += 1
                break
            if cleaned[pos] == ",":
                pos += 1
                continue
            name_start = pos
            while (
                pos < n
                and not cleaned[pos].isspace()
                and cleaned[pos] not in ("=", ",", close_delim)
            ):
                pos += 1
            field_name = cleaned[name_start:pos].strip().lower()
            pos = _skip_ws_and_comments(cleaned, pos)
            if pos >= n or cleaned[pos] != "=":
                # Skip malformed token up to next comma or entry close.
                while pos < n and cleaned[pos] not in (",", close_delim):
                    pos += 1
                continue
            pos += 1  # consume '='
            raw_val, pos = _read_bibtex_value_expr(
                cleaned,
                pos,
                close_delim,
                macros,
                budget,
                max_macro_key_len=max_macro_key_len,
            )
            if field_name and field_name not in fields:
                fields[field_name] = raw_val
            pos = _skip_ws_and_comments(cleaned, pos)
            if pos < n and cleaned[pos] == ",":
                pos += 1

        title = _unescape_bibtex_text(fields.get("title", ""))
        raw_authors = fields.get("author") or fields.get("editor") or ""
        author_list = _normalize_bibtex_person_list(raw_authors)
        primary_author = author_list[0] if author_list else ""
        additional_authors = ", ".join(author_list[1:])[:500]

        raw_translators = fields.get("translator") or ""
        translator_list = _normalize_bibtex_person_list(raw_translators)
        translator = ", ".join(translator_list)[:500]

        isbn = _unescape_bibtex_text(
            fields.get("isbn") or fields.get("isbn13") or fields.get("isbn10") or ""
        )
        publication_year = _normalize_year(
            _unescape_bibtex_text(fields.get("year") or fields.get("date") or "")
        )
        publisher = _unescape_bibtex_text(fields.get("publisher") or "")[:300]
        language = _unescape_bibtex_text(
            fields.get("language") or fields.get("langid") or ""
        )[:80]
        tags = _unescape_bibtex_text(
            fields.get("keywords") or fields.get("tags") or ""
        )
        notes = _combine_notes(
            _unescape_bibtex_text(fields.get("note") or ""),
            _unescape_bibtex_text(fields.get("annote") or ""),
            _unescape_bibtex_text(fields.get("abstract") or ""),
        )

        row_cells = [
            title,
            primary_author,
            additional_authors,
            translator,
            isbn,
            publication_year,
            publisher,
            language,
            tags,
            notes,
        ]
        if not any(row_cells):
            pre_skipped.append(
                {
                    "row_number": entry_index + 1,
                    "title": (cite_key or "(untitled)")[:200],
                    "reason": "Missing title and author",
                    "raw_value": cite_key[:160],
                }
            )
            continue
        rows.append(row_cells)

    return list(BIBLIOGRAPHIC_IMPORT_HEADERS), rows, pre_skipped


def _dedupe_people(raw_values: list[str]) -> list[str]:
    people: list[str] = []
    seen: set[str] = set()
    for raw in raw_values:
        normalized = _flip_last_first_name(raw)
        if not normalized:
            continue
        key = normalized.casefold()
        if key not in seen:
            seen.add(key)
            people.append(normalized)
    return people


def _is_bookward_ris_record(record: dict[str, list[str]]) -> bool:
    """Return True when a RIS record declares Bookward export provenance."""
    for tag in ("DP", "DB"):
        for val in record.get(tag) or ():
            if _collapse_whitespace(val).casefold() == "bookward":
                return True
    return False


def parse_ris_rows(
    text: str,
    *,
    max_entries: int = MAX_BIBLIOGRAPHIC_ENTRIES,
    batch_yield: Callable[[], None] | None = None,
) -> tuple[list[str], list[list[str]], list[dict[str, Any]]]:
    """Parse RIS records delimited by TY  - and ER  - into normalized import rows."""
    cleaned = text.lstrip("\ufeff")
    rows: list[list[str]] = []
    pre_skipped: list[dict[str, Any]] = []
    entry_index = 0

    current_tags: dict[str, list[str]] | None = None
    last_tag: str | None = None

    def _finalize_record(record: dict[str, list[str]]) -> None:
        nonlocal entry_index
        entry_index += 1
        if entry_index > max_entries:
            raise ValueError("CSV exceeds the 20,000-book limit")
        if batch_yield is not None and entry_index % 25 == 0:
            batch_yield()

        title = ""
        for tag in ("TI", "T1", "ST"):
            vals = record.get(tag)
            if vals and vals[0].strip():
                title = _collapse_whitespace(vals[0])
                break

        raw_authors = [*(record.get("A1") or ()), *(record.get("AU") or ())]
        author_list = _dedupe_people(raw_authors)
        primary_author = author_list[0] if author_list else ""
        additional_authors = ", ".join(author_list[1:])[:500]

        translator_list = (
            _dedupe_people(record.get("A2") or [])
            if _is_bookward_ris_record(record)
            else []
        )
        translator = ", ".join(translator_list)[:500]

        isbn_values = [_collapse_whitespace(v) for v in (record.get("SN") or ()) if v.strip()]
        isbn = ", ".join(isbn_values)

        publication_year = ""
        for tag in ("PY", "Y1", "DA"):
            for val in record.get(tag) or ():
                year = _normalize_year(val)
                if year:
                    publication_year = year
                    break
            if publication_year:
                break

        publisher = ""
        for val in record.get("PB") or ():
            cleaned_pub = _collapse_whitespace(val)
            if cleaned_pub:
                publisher = cleaned_pub[:300]
                break

        language = ""
        for val in record.get("LA") or ():
            cleaned_lang = _collapse_whitespace(val)
            if cleaned_lang:
                language = cleaned_lang[:80]
                break

        keywords = [_collapse_whitespace(v) for v in (record.get("KW") or ()) if v.strip()]
        tags = "|||||".join(keywords)

        note_values = [
            *(_collapse_whitespace(v) for v in (record.get("N1") or ()) if v.strip()),
            *(_collapse_whitespace(v) for v in (record.get("AB") or ()) if v.strip()),
        ]
        notes = _combine_notes(*note_values)

        row_cells = [
            title,
            primary_author,
            additional_authors,
            translator,
            isbn,
            publication_year,
            publisher,
            language,
            tags,
            notes,
        ]
        if not any(row_cells):
            record_type = (record.get("TY") or [""])[0].strip()
            pre_skipped.append(
                {
                    "row_number": entry_index + 1,
                    "title": "(untitled)",
                    "reason": "Missing title and author",
                    "raw_value": record_type[:160],
                }
            )
            return
        rows.append(row_cells)

    for raw_line in cleaned.splitlines():
        line = raw_line.rstrip("\r\n")
        stripped_leading = line.lstrip(" \t")
        match = _RIS_TAG_LINE_RE.match(stripped_leading)
        if match:
            tag = match.group(1)
            value = (match.group(2) if match.group(2) is not None else match.group(3) or "").strip()
            if tag == "TY":
                if current_tags is not None:
                    _finalize_record(current_tags)
                current_tags = {"TY": [value]}
                last_tag = "TY"
            elif tag == "ER":
                if current_tags is not None:
                    _finalize_record(current_tags)
                    current_tags = None
                last_tag = None
            elif current_tags is not None:
                current_tags.setdefault(tag, []).append(value)
                last_tag = tag
            continue

        if current_tags is not None and last_tag and last_tag != "TY":
            continuation = line.strip()
            if continuation:
                bucket = current_tags[last_tag]
                bucket[-1] = f"{bucket[-1]} {continuation}".strip() if bucket[-1] else continuation

    if current_tags is not None:
        _finalize_record(current_tags)

    return list(BIBLIOGRAPHIC_IMPORT_HEADERS), rows, pre_skipped


def try_load_bibliographic_rows(
    text: str,
    *,
    filename: str | None = None,
    max_entries: int = MAX_BIBLIOGRAPHIC_ENTRIES,
    max_value_chars: int | None = None,
    max_expanded_chars: int | None = None,
    max_string_directives: int | None = None,
    batch_yield: Callable[[], None] | None = None,
) -> tuple[str, list[str], list[list[str]], list[dict[str, Any]]] | None:
    """Detect and parse BibTeX or RIS text into normalized import rows."""
    detected = detect_bibliographic_format(text, filename=filename)
    if detected == BIBTEX_SOURCE:
        headers, rows, pre_skipped = parse_bibtex_rows(
            text,
            max_entries=max_entries,
            max_value_chars=max_value_chars,
            max_expanded_chars=max_expanded_chars,
            max_string_directives=max_string_directives,
            batch_yield=batch_yield,
        )
        if rows or pre_skipped:
            return BIBTEX_SOURCE, headers, rows, pre_skipped
        return None
    if detected == RIS_SOURCE:
        headers, rows, pre_skipped = parse_ris_rows(
            text, max_entries=max_entries, batch_yield=batch_yield
        )
        if rows or pre_skipped:
            return RIS_SOURCE, headers, rows, pre_skipped
        return None
    return None
