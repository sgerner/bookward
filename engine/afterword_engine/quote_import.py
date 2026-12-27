"""Bulk quote importer for Kindle, Readwise CSV, and Kobo highlight exports."""

from __future__ import annotations

import csv
import io
import json
import re
import sqlite3
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .book_quotes import (
    MAX_BOOK_QUOTE_LOCATION_LENGTH,
    MAX_BOOK_QUOTE_NOTE_LENGTH,
    MAX_BOOK_QUOTE_TAG_LENGTH,
    MAX_BOOK_QUOTE_TAGS,
    MAX_BOOK_QUOTE_TEXT_LENGTH,
    normalize_quote_tag,
    normalize_quote_text,
    parse_stored_quote_tags,
    validate_quote_location,
    validate_quote_note,
    validate_quote_tags,
    validate_quote_text,
)
from .database import connect, transaction
from .identity import (
    AsymmetricIdentityLookup,
    book_identity,
    book_identity_match_index,
    book_identity_matches,
)
from .reading_history_duplicates import _merge_notes, _quote_dedupe_key

MAX_QUOTE_IMPORT_BYTES = 10_000_000
MAX_PREVIEW_ITEMS = 25
MAX_UNMATCHED_BOOKS = 50
_SQLITE_MAGIC_HEADER = b"SQLite format 3\x00"

_KINDLE_SEPARATOR_RE = re.compile(r"(?m)^[^\S\n]*={5,}\s*$")
_KINDLE_AUTHOR_PAREN_RE = re.compile(r"^(?P<title>.+?)\s*\((?P<author>[^()]+)\)\s*$")
_KINDLE_PAGE_RE = re.compile(
    r"\bpage\s+([1-9]\d*(?:\s*[-–]\s*[1-9]\d*)?)\b",
    re.IGNORECASE,
)
_KINDLE_LOCATION_RE = re.compile(
    r"\b(?:location|loc\.?)\s+(\d+(?:\s*[-–]\s*\d+)?)\b",
    re.IGNORECASE,
)
_KINDLE_RANGE_NUMS_RE = re.compile(r"^(\d+)(?:\s*[-–]\s*(\d+))?$")
_KINDLE_HIGHLIGHT_RE = re.compile(r"\b(?:highlight|clipping|clip)\b", re.IGNORECASE)
_KINDLE_NOTE_RE = re.compile(r"\bnote\b", re.IGNORECASE)
_KINDLE_BOOKMARK_RE = re.compile(r"\bbookmark\b", re.IGNORECASE)
_KINDLE_LOC_LINE_RE = re.compile(r"^Kindle loc\.\s+\S+$", re.IGNORECASE)

_ACTION_TAG_TOKEN_RE = re.compile(
    r"(?<!\S)\.(?P<name>[A-Za-z][A-Za-z0-9_-]*)(?=$|[\s,;])"
)
_ACTION_STITCH_RE = re.compile(r"^c([1-9]\d*)$", re.IGNORECASE)
_ACTION_HEADING_RE = re.compile(r"^h([1-3])$", re.IGNORECASE)
_ACTION_HEADING_LINE_RE = re.compile(
    r"^\s*\.h([1-3])(?:\s+(?P<heading>.*))?$",
    re.IGNORECASE,
)
_KOBO_TEXT_SEPARATOR_RE = re.compile(r"(?m)^[^\S\n]*-{3,}\s*$")
_KOBO_TEXT_KV_RE = re.compile(
    r"^(?P<key>book|title|book title|author|book author|by|chapter|section|location|page|progress|percent|highlight|quote|text|note|annotation|tags?)\s*:\s*(?P<val>.*)$",
    re.IGNORECASE,
)
_KOBO_TEXT_HEADER_RE = re.compile(
    r"(?im)^[^\S\n]*(?:exported\s+from\s+kobo|kobo\s+(?:highlights|annotations|notes|export))\b"
)
_KOBO_TEXT_BY_AUTHOR_RE = re.compile(r"^by\s+(?P<author>.+?)\s*$", re.IGNORECASE)


@dataclass
class ParsedQuoteCandidate:
    """A single parsed highlight ready for book matching and validation."""

    book_title: str
    book_author: str
    quote_text: str
    location_type: str | None
    location_value: str | None
    note: str
    tags: list[str] = field(default_factory=list)


@dataclass
class _KindleHighlightRecord:
    book_key: tuple[str, str]
    book_title: str
    book_author: str
    quote_text: str
    page_value: str | None
    kindle_location: str | None
    loc_range: tuple[int, int] | None
    user_note: str = ""


@dataclass
class _KindleNoteRecord:
    book_key: tuple[str, str]
    note_text: str
    page_value: str | None
    loc_range: tuple[int, int] | None


@dataclass
class ParsedImportFile:
    """Structured output of format detection and parsing."""

    source: str
    total_entries: int
    candidates: list[ParsedQuoteCandidate]
    skipped_bookmarks: int
    skipped_invalid: int


@dataclass
class _PlannedQuoteOp:
    read_id: int
    book_title: str
    book_author: str
    quote_text: str
    location_type: str | None
    location_value: str | None
    note: str
    action: str  # "import" | "merge_note" | "duplicate"
    existing_quote_id: int | None = None
    tags: list[str] = field(default_factory=list)


def _decode_upload_text(content: bytes) -> str:
    if not content or not content.strip():
        raise ValueError(
            "Uploaded file is empty. Upload a Kindle My Clippings.txt, Readwise CSV, "
            "or Kobo export file."
        )
    if len(content) > MAX_QUOTE_IMPORT_BYTES:
        raise ValueError("File is larger than 10 MB.")
    if content.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            text = content.decode("utf-16")
        except UnicodeDecodeError as exc:
            raise ValueError(
                "Could not decode file text. Save the export as UTF-8 and try again."
            ) from exc
    else:
        try:
            text = content.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise ValueError(
                "Could not decode file as UTF-8. Save the export as UTF-8 and try again."
            ) from exc
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    if not normalized.strip():
        raise ValueError(
            "Uploaded file is empty. Upload a Kindle My Clippings.txt, Readwise CSV, "
            "or Kobo export file."
        )
    return normalized


def _normalize_import_tags(raw_tags: list[str]) -> list[str]:
    """Normalize, deduplicate, and enforce tag length/count limits for imports."""
    normalized: list[str] = []
    seen: set[str] = set()
    for raw in raw_tags:
        if not isinstance(raw, str):
            continue
        cleaned = normalize_quote_tag(raw.lstrip(".#"))
        if not cleaned:
            continue
        if len(cleaned) > MAX_BOOK_QUOTE_TAG_LENGTH:
            cleaned = cleaned[:MAX_BOOK_QUOTE_TAG_LENGTH].rstrip()
            if not cleaned:
                continue
        if cleaned in seen:
            continue
        seen.add(cleaned)
        normalized.append(cleaned)
        if len(normalized) >= MAX_BOOK_QUOTE_TAGS:
            break
    return validate_quote_tags(normalized)


def _parse_comma_tags(raw: str | list[Any] | None) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, (list, tuple)):
        parts: list[str] = []
        for item in raw:
            if isinstance(item, str):
                parts.extend(item.split(","))
        return _normalize_import_tags(parts)
    if isinstance(raw, str):
        if not raw.strip():
            return []
        return _normalize_import_tags(raw.split(","))
    return []


def _merge_quote_tags(primary: list[str], secondary: list[str]) -> list[str]:
    return _normalize_import_tags([*primary, *secondary])


def _truncate_chapter_heading(raw: str) -> str:
    cleaned = re.sub(r"\s+", " ", normalize_quote_text(raw)).strip()
    if len(cleaned) > MAX_BOOK_QUOTE_LOCATION_LENGTH:
        cleaned = cleaned[:MAX_BOOK_QUOTE_LOCATION_LENGTH].rstrip()
    return cleaned


def _edge_action_tags(line: str) -> list[re.Match[str]]:
    """Return the dot tokens that start or end a line.

    A dot word in the middle of a sentence (``the .env file``) is prose.
    """
    tokens = list(_ACTION_TAG_TOKEN_RE.finditer(line))
    edges: set[int] = set()
    cursor = 0
    for match in tokens:
        if line[cursor : match.start()].strip(" \t,;"):
            break
        edges.add(match.start())
        cursor = match.end()
    cursor = len(line)
    for match in reversed(tokens):
        if line[match.end() : cursor].strip(" \t,;"):
            break
        edges.add(match.start())
        cursor = match.start()
    return [match for match in tokens if match.start() in edges]


def _parse_note_action_tags(
    note: str,
) -> tuple[str, list[str], int | None, list[tuple[int, str | None]]]:
    """Extract inline Action Tags from a note while leaving ordinary prose intact.

    Returns ``(cleaned_note, extracted_tags, stitch_index, headings)`` where each
    heading tuple is ``(level, inline_heading_text_or_none)``.
    """
    if not note or "." not in note:
        return note, [], None, []

    extracted_tags: list[str] = []
    stitch_index: int | None = None
    headings: list[tuple[int, str | None]] = []
    out_lines: list[str] = []
    found_any = False

    for raw_line in note.split("\n"):
        if _KINDLE_LOC_LINE_RE.match(raw_line.strip()):
            out_lines.append(raw_line.strip())
            continue

        heading_line_match = _ACTION_HEADING_LINE_RE.match(raw_line)
        if heading_line_match:
            level = int(heading_line_match.group(1))
            rest = (heading_line_match.group("heading") or "").strip()
            if rest and not _ACTION_TAG_TOKEN_RE.match(rest):
                # Inline heading text on the same line, e.g. ".h1 Chapter 3: Arrival"
                headings.append((level, rest))
                found_any = True
                continue

        line_tokens = _edge_action_tags(raw_line)
        if not line_tokens:
            out_lines.append(raw_line)
            continue

        found_any = True
        pieces: list[str] = []
        cursor = 0
        for match in line_tokens:
            token_name = match.group("name")
            stitch_match = _ACTION_STITCH_RE.match(token_name)
            heading_match = _ACTION_HEADING_RE.match(token_name)
            if stitch_match:
                if stitch_index is None:
                    stitch_index = int(stitch_match.group(1))
            elif heading_match:
                headings.append((int(heading_match.group(1)), None))
            else:
                extracted_tags.append(token_name)

            pieces.append(raw_line[cursor : match.start()])
            end_pos = match.end()
            # Consume trailing comma/semicolon directly attached to the stripped token.
            if end_pos < len(raw_line) and raw_line[end_pos] in ",;":
                end_pos += 1
            cursor = end_pos

        pieces.append(raw_line[cursor:])
        rebuilt = re.sub(r"[ \t]{2,}", " ", "".join(pieces)).strip()
        if rebuilt:
            out_lines.append(rebuilt)

    if not found_any:
        return note, [], None, []

    cleaned_note = "\n".join(line for line in out_lines if line.strip()).strip()
    return cleaned_note, _normalize_import_tags(extracted_tags), stitch_index, headings


def _note_without_kindle_loc(note: str) -> str:
    if not note:
        return ""
    kept = [
        line
        for line in note.split("\n")
        if line.strip() and not _KINDLE_LOC_LINE_RE.match(line.strip())
    ]
    return "\n".join(kept).strip()


def _active_chapter_heading(active_headings: dict[int, str]) -> str | None:
    for level in (3, 2, 1):
        val = active_headings.get(level)
        if val:
            return val
    return None


def _apply_action_tags(
    candidates: list[ParsedQuoteCandidate],
) -> list[ParsedQuoteCandidate]:
    """Normalize inline Action Tags (.cN, .h1-.h3, .tag) per book in source order."""
    output: list[ParsedQuoteCandidate] = []
    # Per-book heading context: level (1..3) -> heading string
    headings_by_book: dict[tuple[str, str], dict[int, str]] = {}
    # Per-book active stitch group: (target_candidate, next_expected_index)
    stitch_by_book: dict[tuple[str, str], tuple[ParsedQuoteCandidate, int]] = {}

    for candidate in candidates:
        book_key = (
            candidate.book_title.strip().casefold(),
            candidate.book_author.strip().casefold(),
        )
        cleaned_note, inline_tags, stitch_idx, headings = _parse_note_action_tags(
            candidate.note
        )
        combined_tags = _merge_quote_tags(candidate.tags, inline_tags)

        book_headings = headings_by_book.setdefault(book_key, {})
        consumed_as_heading = False
        if headings:
            has_inline_heading = False
            for level, inline_text in headings:
                heading_value = _truncate_chapter_heading(
                    inline_text if inline_text is not None else candidate.quote_text
                )
                if heading_value:
                    book_headings[level] = heading_value
                    for deeper in range(level + 1, 4):
                        book_headings.pop(deeper, None)
                if inline_text is not None:
                    has_inline_heading = True

            # A highlight whose note only sets a .h1/.h2/.h3 marker (no inline
            # heading text, no stitch command, no extra user note, and no tags)
            # acts as a heading marker rather than a standalone quote.
            if (
                not has_inline_heading
                and stitch_idx is None
                and not combined_tags
                and not _note_without_kindle_loc(cleaned_note)
            ):
                consumed_as_heading = True

        if consumed_as_heading:
            continue

        loc_type = candidate.location_type
        loc_val = candidate.location_value
        if loc_type is None and loc_val is None:
            active_heading = _active_chapter_heading(book_headings)
            if active_heading:
                loc_type = "chapter"
                loc_val = active_heading

        normalized_candidate = ParsedQuoteCandidate(
            book_title=candidate.book_title,
            book_author=candidate.book_author,
            quote_text=candidate.quote_text,
            location_type=loc_type,
            location_value=loc_val,
            note=cleaned_note,
            tags=combined_tags,
        )

        if stitch_idx == 1:
            output.append(normalized_candidate)
            stitch_by_book[book_key] = (normalized_candidate, 2)
            continue

        if stitch_idx is not None and stitch_idx >= 2:
            active_stitch = stitch_by_book.get(book_key)
            if active_stitch is not None and active_stitch[1] == stitch_idx:
                target = active_stitch[0]
                stitched_text = normalize_quote_text(
                    f"{target.quote_text} {normalized_candidate.quote_text}"
                )
                stitched_note = _merge_notes(target.note, normalized_candidate.note)
                # An oversized stitch would be rejected later, losing every part.
                if (
                    len(stitched_text) > MAX_BOOK_QUOTE_TEXT_LENGTH
                    or len(stitched_note) > MAX_BOOK_QUOTE_NOTE_LENGTH
                ):
                    del stitch_by_book[book_key]
                    output.append(normalized_candidate)
                    continue
                target.quote_text = stitched_text
                target.note = stitched_note
                target.tags = _merge_quote_tags(target.tags, normalized_candidate.tags)
                if target.location_type is None and normalized_candidate.location_type is not None:
                    target.location_type = normalized_candidate.location_type
                    target.location_value = normalized_candidate.location_value
                stitch_by_book[book_key] = (target, stitch_idx + 1)
                continue

        output.append(normalized_candidate)

    return output


def _parse_range_bounds(raw: str | None) -> tuple[int, int] | None:
    if not raw:
        return None
    match = _KINDLE_RANGE_NUMS_RE.match(raw.strip())
    if not match:
        return None
    start = int(match.group(1))
    end = int(match.group(2)) if match.group(2) is not None else start
    if end < start:
        start, end = end, start
    return (start, end)


def _normalize_range_label(raw: str) -> str:
    cleaned = re.sub(r"\s*[-–]\s*", "-", raw.strip())
    return cleaned


def _split_kindle_title_author(header_line: str) -> tuple[str, str]:
    cleaned = header_line.lstrip("\ufeff").strip()
    if not cleaned:
        return "", ""
    match = _KINDLE_AUTHOR_PAREN_RE.match(cleaned)
    if match:
        title = match.group("title").strip()
        author = match.group("author").strip()
        if title:
            return title, author
    return cleaned, ""


def _ranges_overlap(a: tuple[int, int], b: tuple[int, int]) -> bool:
    return a[0] <= b[1] and b[0] <= a[1]


def _append_kindle_location_note(user_note: str, kindle_location: str | None) -> str:
    clean_note = normalize_quote_text(user_note)
    if not kindle_location:
        return clean_note
    loc_tag = f"Kindle loc. {kindle_location}"
    if not clean_note:
        return loc_tag
    if loc_tag.casefold() in clean_note.casefold():
        return clean_note
    return f"{clean_note}\n{loc_tag}"


def _parse_kindle_clippings(text: str) -> ParsedImportFile:
    raw_blocks = _KINDLE_SEPARATOR_RE.split(text)
    highlights: list[_KindleHighlightRecord] = []
    notes: list[_KindleNoteRecord] = []
    skipped_bookmarks = 0
    skipped_invalid = 0
    total_entries = 0

    for block in raw_blocks:
        stripped_block = block.strip()
        if not stripped_block:
            continue
        total_entries += 1
        lines = stripped_block.split("\n")
        header_line = lines[0].lstrip("\ufeff").strip()
        if not header_line or len(lines) < 2:
            skipped_invalid += 1
            continue

        meta_line = lines[1].strip()
        body_lines = lines[2:]
        while body_lines and not body_lines[0].strip():
            body_lines = body_lines[1:]
        body_text = normalize_quote_text("\n".join(body_lines))

        if _KINDLE_BOOKMARK_RE.search(meta_line):
            skipped_bookmarks += 1
            continue

        is_note = bool(_KINDLE_NOTE_RE.search(meta_line))
        is_highlight = bool(_KINDLE_HIGHLIGHT_RE.search(meta_line))
        if not is_note and not is_highlight:
            skipped_invalid += 1
            continue

        title, author = _split_kindle_title_author(header_line)
        if not title:
            skipped_invalid += 1
            continue

        page_match = _KINDLE_PAGE_RE.search(meta_line)
        page_value: str | None = None
        if page_match:
            try:
                _, validated_page = validate_quote_location("page", page_match.group(1))
                page_value = validated_page
            except ValueError:
                page_value = None

        loc_match = _KINDLE_LOCATION_RE.search(meta_line)
        kindle_location: str | None = None
        loc_range: tuple[int, int] | None = None
        if loc_match:
            kindle_location = _normalize_range_label(loc_match.group(1))
            loc_range = _parse_range_bounds(kindle_location)

        book_key = (title.casefold(), author.casefold())

        if is_note and not is_highlight:
            if not body_text:
                skipped_invalid += 1
                continue
            notes.append(
                _KindleNoteRecord(
                    book_key=book_key,
                    note_text=body_text,
                    page_value=page_value,
                    loc_range=loc_range,
                )
            )
            continue

        if not body_text:
            skipped_invalid += 1
            continue

        highlights.append(
            _KindleHighlightRecord(
                book_key=book_key,
                book_title=title,
                book_author=author,
                quote_text=body_text,
                page_value=page_value,
                kindle_location=kindle_location,
                loc_range=loc_range,
            )
        )

    # Pair per-book notes onto matching highlights by location overlap or page match.
    highlights_by_book: dict[tuple[str, str], list[_KindleHighlightRecord]] = {}
    for hl in highlights:
        highlights_by_book.setdefault(hl.book_key, []).append(hl)

    for note_rec in notes:
        book_highlights = highlights_by_book.get(note_rec.book_key)
        if not book_highlights:
            skipped_invalid += 1
            continue

        paired: _KindleHighlightRecord | None = None
        if note_rec.loc_range is not None:
            for candidate in reversed(book_highlights):
                if candidate.loc_range is not None and _ranges_overlap(
                    candidate.loc_range, note_rec.loc_range
                ):
                    paired = candidate
                    break
        if paired is None and note_rec.page_value is not None:
            for candidate in reversed(book_highlights):
                if candidate.page_value == note_rec.page_value:
                    paired = candidate
                    break

        if paired is None:
            skipped_invalid += 1
            continue

        paired.user_note = _merge_notes(paired.user_note, note_rec.note_text)

    candidates: list[ParsedQuoteCandidate] = []
    for hl in highlights:
        if hl.page_value is not None:
            loc_type: str | None = "page"
            loc_val: str | None = hl.page_value
            final_note = hl.user_note
        else:
            loc_type = None
            loc_val = None
            final_note = _append_kindle_location_note(hl.user_note, hl.kindle_location)
        candidates.append(
            ParsedQuoteCandidate(
                book_title=hl.book_title,
                book_author=hl.book_author,
                quote_text=hl.quote_text,
                location_type=loc_type,
                location_value=loc_val,
                note=final_note,
            )
        )

    return ParsedImportFile(
        source="kindle_clippings",
        total_entries=total_entries,
        candidates=candidates,
        skipped_bookmarks=skipped_bookmarks,
        skipped_invalid=skipped_invalid,
    )


def _detect_readwise_csv_headers(text: str) -> dict[str, int] | None:
    reader = csv.reader(io.StringIO(text))
    try:
        header = next(reader)
    except (StopIteration, csv.Error):
        return None
    if not header:
        return None
    col_map: dict[str, int] = {}
    for idx, raw_name in enumerate(header):
        cleaned = raw_name.lstrip("\ufeff").strip().casefold()
        if cleaned and cleaned not in col_map:
            col_map[cleaned] = idx
    if "highlight" in col_map and "book title" in col_map:
        return col_map
    return None


def _map_readwise_location(
    raw_type: str,
    raw_value: str,
    user_note: str,
) -> tuple[str | None, str | None, str]:
    loc_type_norm = raw_type.strip().casefold()
    loc_val_clean = raw_value.strip()
    clean_note = normalize_quote_text(user_note)

    if not loc_val_clean:
        return None, None, clean_note

    if loc_type_norm in {"page", "pages"}:
        try:
            validated_type, validated_val = validate_quote_location("page", loc_val_clean)
            return validated_type, validated_val, clean_note
        except ValueError:
            return None, None, clean_note

    if loc_type_norm == "chapter":
        try:
            validated_type, validated_val = validate_quote_location(
                "chapter", loc_val_clean
            )
            return validated_type, validated_val, clean_note
        except ValueError:
            return None, None, clean_note

    if loc_type_norm in {"percent", "percentage"}:
        try:
            validated_type, validated_val = validate_quote_location(
                "percent", loc_val_clean
            )
            return validated_type, validated_val, clean_note
        except ValueError:
            return None, None, clean_note

    if loc_type_norm in {"location", "kindle", "kindle_location", ""}:
        normalized_loc = _normalize_range_label(loc_val_clean)
        if _parse_range_bounds(normalized_loc) is not None or loc_type_norm != "":
            return None, None, _append_kindle_location_note(clean_note, normalized_loc)

    return None, None, clean_note


def _parse_readwise_csv(text: str, col_map: dict[str, int]) -> ParsedImportFile:
    reader = csv.reader(io.StringIO(text))

    highlight_idx = col_map["highlight"]
    title_idx = col_map["book title"]
    author_idx = col_map.get("book author")
    note_idx = col_map.get("note")
    tags_idx = col_map.get("tags") if "tags" in col_map else col_map.get("tag")
    loc_idx = col_map.get("location")
    loc_type_idx = col_map.get("location type")

    def _cell(row: list[str], idx: int | None) -> str:
        if idx is None or idx >= len(row):
            return ""
        return row[idx]

    candidates: list[ParsedQuoteCandidate] = []
    skipped_invalid = 0
    total_entries = 0

    try:
        next(reader, None)  # skip header

        for row in reader:
            if not any(cell.strip() for cell in row):
                continue
            total_entries += 1
            title = _cell(row, title_idx).strip()
            author = _cell(row, author_idx).strip()
            raw_highlight = normalize_quote_text(_cell(row, highlight_idx))
            raw_note = _cell(row, note_idx)
            raw_tags = _cell(row, tags_idx)
            raw_loc = _cell(row, loc_idx)
            raw_loc_type = _cell(row, loc_type_idx)

            if not title or not raw_highlight:
                skipped_invalid += 1
                continue

            loc_type, loc_val, final_note = _map_readwise_location(
                raw_loc_type, raw_loc, raw_note
            )
            candidates.append(
                ParsedQuoteCandidate(
                    book_title=title,
                    book_author=author,
                    quote_text=raw_highlight,
                    location_type=loc_type,
                    location_value=loc_val,
                    note=final_note,
                    tags=_parse_comma_tags(raw_tags),
                )
            )
    except csv.Error as exc:
        raise ValueError("CSV is malformed") from exc

    return ParsedImportFile(
        source="readwise_csv",
        total_entries=total_entries,
        candidates=candidates,
        skipped_bookmarks=0,
        skipped_invalid=skipped_invalid,
    )


def _format_progress_percent(raw_progress: Any) -> tuple[str | None, str | None]:
    if raw_progress is None or raw_progress == "":
        return None, None
    try:
        if isinstance(raw_progress, str):
            cleaned = raw_progress.strip().rstrip("%").strip()
            if not cleaned:
                return None, None
            value = float(cleaned)
            if raw_progress.strip().endswith("%"):
                pct = value
            else:
                pct = value * 100.0 if 0.0 <= value <= 1.0 else value
        else:
            value = float(raw_progress)
            pct = value * 100.0 if 0.0 <= value <= 1.0 else value
    except (TypeError, ValueError, OverflowError):
        return None, None
    if pct < 0.0 or pct > 100.0:
        return None, None
    rounded = round(pct, 1)
    formatted = str(int(rounded)) if rounded.is_integer() else f"{rounded:g}"
    try:
        return validate_quote_location("percent", formatted)
    except ValueError:
        return None, None


def _resolve_kobo_location(
    chapter: str | None,
    page: Any,
    progress: Any,
    location_type: str | None = None,
    location_value: str | None = None,
) -> tuple[str | None, str | None]:
    if location_type and location_value:
        try:
            return validate_quote_location(location_type, str(location_value))
        except ValueError:
            pass
    if page is not None and str(page).strip():
        try:
            return validate_quote_location("page", str(page).strip())
        except ValueError:
            pass
    if chapter and str(chapter).strip():
        cleaned_chapter = _truncate_chapter_heading(str(chapter))
        if cleaned_chapter:
            try:
                return validate_quote_location("chapter", cleaned_chapter)
            except ValueError:
                pass
    return _format_progress_percent(progress)


def _parse_kobo_sqlite_bytes(content: bytes) -> ParsedImportFile:
    """Read highlights from an uploaded KoboReader.sqlite file strictly read-only."""
    with tempfile.TemporaryDirectory(prefix="bookward-kobo-") as tmp_dir:
        db_path = Path(tmp_dir) / "KoboReader.sqlite"
        db_path.write_bytes(content)
        uri = f"{db_path.as_uri()}?mode=ro&immutable=1"
        con: sqlite3.Connection | None = None
        try:
            con = sqlite3.connect(uri, uri=True)
            con.row_factory = sqlite3.Row
            table_rows = con.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
            table_names = {str(row["name"]).casefold(): str(row["name"]) for row in table_rows}
            bookmark_table = table_names.get("bookmark")
            content_table = table_names.get("content")
            if not bookmark_table or not content_table:
                raise ValueError(
                    "SQLite database is not a valid KoboReader.sqlite export "
                    "(missing Bookmark or content tables)."
                )

            bookmark_cols = {
                str(row["name"]).casefold(): str(row["name"])
                for row in con.execute(f'PRAGMA table_info("{bookmark_table}")').fetchall()
            }
            content_cols = {
                str(row["name"]).casefold(): str(row["name"])
                for row in con.execute(f'PRAGMA table_info("{content_table}")').fetchall()
            }

            if "text" not in bookmark_cols or "volumeid" not in bookmark_cols:
                raise ValueError(
                    "SQLite database is not a valid KoboReader.sqlite export "
                    "(Bookmark table is missing required columns)."
                )
            if "contentid" not in content_cols or "title" not in content_cols:
                raise ValueError(
                    "SQLite database is not a valid KoboReader.sqlite export "
                    "(content table is missing required columns)."
                )

            bm_text_col = bookmark_cols["text"]
            bm_vol_col = bookmark_cols["volumeid"]
            bm_content_col = bookmark_cols.get("contentid")
            bm_annotation_col = bookmark_cols.get("annotation")
            bm_progress_col = bookmark_cols.get("chapterprogress")
            bm_date_col = bookmark_cols.get("datecreated")
            bm_hidden_col = bookmark_cols.get("hidden")

            c_id_col = content_cols["contentid"]
            c_title_col = content_cols["title"]
            c_attr_col = content_cols.get("attribution")
            c_book_title_col = content_cols.get("booktitle")

            select_parts = [
                f'b."{bm_vol_col}" AS volume_id',
                f'b."{bm_text_col}" AS quote_text',
                f'b."{bm_content_col}" AS content_id' if bm_content_col else "NULL AS content_id",
                f'b."{bm_annotation_col}" AS annotation' if bm_annotation_col else "NULL AS annotation",
                f'b."{bm_progress_col}" AS chapter_progress' if bm_progress_col else "NULL AS chapter_progress",
                f'b."{bm_hidden_col}" AS hidden' if bm_hidden_col else "NULL AS hidden",
            ]
            order_clause = (
                f'ORDER BY COALESCE(b."{bm_date_col}", \'\') ASC, b.rowid ASC'
                if bm_date_col
                else "ORDER BY b.rowid ASC"
            )
            bookmark_rows = con.execute(
                f'SELECT {", ".join(select_parts)} FROM "{bookmark_table}" b {order_clause}'
            ).fetchall()

            content_select = [
                f'"{c_id_col}" AS content_id',
                f'"{c_title_col}" AS title',
                f'"{c_attr_col}" AS attribution' if c_attr_col else "NULL AS attribution",
                f'"{c_book_title_col}" AS book_title' if c_book_title_col else "NULL AS book_title",
            ]
            content_map: dict[str, dict[str, str]] = {}
            for crow in con.execute(
                f'SELECT {", ".join(content_select)} FROM "{content_table}"'
            ).fetchall():
                cid = str(crow["content_id"] or "")
                if not cid:
                    continue
                content_map[cid] = {
                    "title": str(crow["title"] or "").strip(),
                    "attribution": str(crow["attribution"] or "").strip(),
                    "book_title": str(crow["book_title"] or "").strip(),
                }
        except sqlite3.Error as exc:
            raise ValueError(
                "Could not read Kobo SQLite database. Ensure the file is a valid, "
                "unencrypted KoboReader.sqlite export."
            ) from exc
        finally:
            if con is not None:
                con.close()

    candidates: list[ParsedQuoteCandidate] = []
    skipped_bookmarks = 0
    skipped_invalid = 0
    total_entries = 0

    for row in bookmark_rows:
        hidden_val = str(row["hidden"] or "").strip().casefold()
        if hidden_val in {"true", "1"}:
            continue
        total_entries += 1

        raw_text = normalize_quote_text(str(row["quote_text"] or ""))
        if not raw_text:
            skipped_bookmarks += 1
            continue

        vol_id = str(row["volume_id"] or "")
        cid = str(row["content_id"] or "")
        book_meta = content_map.get(vol_id) or {}
        chap_meta = content_map.get(cid) or content_map.get(cid.split("#", 1)[0]) or {}

        book_title = book_meta.get("title") or chap_meta.get("book_title") or ""
        book_author = book_meta.get("attribution") or chap_meta.get("attribution") or ""
        if not book_title:
            skipped_invalid += 1
            continue

        chapter_title = chap_meta.get("title") or ""
        if chapter_title.casefold() == book_title.casefold():
            chapter_title = ""

        loc_type, loc_val = _resolve_kobo_location(
            chapter=chapter_title,
            page=None,
            progress=row["chapter_progress"],
        )
        note = normalize_quote_text(str(row["annotation"] or ""))
        candidates.append(
            ParsedQuoteCandidate(
                book_title=book_title,
                book_author=book_author,
                quote_text=raw_text,
                location_type=loc_type,
                location_value=loc_val,
                note=note,
            )
        )

    return ParsedImportFile(
        source="kobo_sqlite",
        total_entries=total_entries,
        candidates=candidates,
        skipped_bookmarks=skipped_bookmarks,
        skipped_invalid=skipped_invalid,
    )


def _extract_kobo_json_item(
    item: dict[str, Any],
    default_title: str = "",
    default_author: str = "",
) -> tuple[ParsedQuoteCandidate | None, str]:
    """Return ``(candidate, status)`` where status is 'ok', 'bookmark', or 'invalid'."""
    raw_text = (
        item.get("text")
        or item.get("Text")
        or item.get("highlight")
        or item.get("quote_text")
        or item.get("quote")
        or item.get("content")
        or ""
    )
    if not isinstance(raw_text, str):
        raw_text = str(raw_text)
    quote_text = normalize_quote_text(raw_text)
    if not quote_text:
        return None, "bookmark"

    raw_title = (
        item.get("book_title")
        or item.get("bookTitle")
        or item.get("BookTitle")
        or item.get("title")
        or item.get("Title")
        or (item.get("book") if isinstance(item.get("book"), str) else "")
        or default_title
    )
    raw_author = (
        item.get("book_author")
        or item.get("bookAuthor")
        or item.get("BookAuthor")
        or item.get("author")
        or item.get("Author")
        or item.get("attribution")
        or item.get("Attribution")
        or default_author
    )
    book_title = str(raw_title or "").strip()
    book_author = str(raw_author or "").strip()
    if not book_title:
        return None, "invalid"

    raw_note = (
        item.get("note")
        or item.get("Note")
        or item.get("annotation")
        or item.get("Annotation")
        or item.get("comment")
        or ""
    )
    note = normalize_quote_text(str(raw_note)) if raw_note is not None else ""

    chapter = (
        item.get("chapter")
        or item.get("chapter_title")
        or item.get("Chapter")
        or item.get("section")
        or None
    )
    page = item.get("page") if item.get("page") is not None else item.get("Page")
    progress = (
        item.get("percent")
        if item.get("percent") is not None
        else item.get("progress")
        if item.get("progress") is not None
        else item.get("chapter_progress")
        if item.get("chapter_progress") is not None
        else item.get("ChapterProgress")
    )
    loc_type_raw = item.get("location_type")
    loc_val_raw = item.get("location_value")
    loc_type, loc_val = _resolve_kobo_location(
        chapter=str(chapter) if chapter is not None else None,
        page=page,
        progress=progress,
        location_type=str(loc_type_raw) if loc_type_raw is not None else None,
        location_value=str(loc_val_raw) if loc_val_raw is not None else None,
    )
    tags = _parse_comma_tags(item.get("tags"))
    return (
        ParsedQuoteCandidate(
            book_title=book_title,
            book_author=book_author,
            quote_text=quote_text,
            location_type=loc_type,
            location_value=loc_val,
            note=note,
            tags=tags,
        ),
        "ok",
    )


def _parse_kobo_json(text: str) -> ParsedImportFile:
    try:
        payload = json.loads(text)
    except (json.JSONDecodeError, RecursionError) as exc:
        raise ValueError("Kobo JSON export is malformed.") from exc

    records: list[tuple[dict[str, Any], str, str]] = []
    recognized = False

    if isinstance(payload, list):
        recognized = True
        for entry in payload:
            if isinstance(entry, dict):
                records.append((entry, "", ""))
    elif isinstance(payload, dict):
        if isinstance(payload.get("books"), list):
            recognized = True
            for book in payload["books"]:
                if not isinstance(book, dict):
                    continue
                b_title = str(
                    book.get("title")
                    or book.get("book_title")
                    or book.get("bookTitle")
                    or ""
                ).strip()
                b_author = str(
                    book.get("author")
                    or book.get("book_author")
                    or book.get("attribution")
                    or ""
                ).strip()
                items_list = (
                    book.get("highlights")
                    or book.get("annotations")
                    or book.get("bookmarks")
                    or book.get("quotes")
                    or []
                )
                if isinstance(items_list, list):
                    for entry in items_list:
                        if isinstance(entry, dict):
                            records.append((entry, b_title, b_author))
        else:
            for list_key in ("highlights", "annotations", "bookmarks", "quotes"):
                if isinstance(payload.get(list_key), list):
                    recognized = True
                    b_title = str(
                        payload.get("title")
                        or payload.get("book_title")
                        or payload.get("bookTitle")
                        or ""
                    ).strip()
                    b_author = str(
                        payload.get("author")
                        or payload.get("book_author")
                        or payload.get("attribution")
                        or ""
                    ).strip()
                    for entry in payload[list_key]:
                        if isinstance(entry, dict):
                            records.append((entry, b_title, b_author))
                    break

    if not recognized:
        raise ValueError(
            "Unrecognized JSON highlights format. Expected a Kobo JSON export with "
            "highlights, annotations, bookmarks, or books."
        )

    candidates: list[ParsedQuoteCandidate] = []
    skipped_bookmarks = 0
    skipped_invalid = 0
    total_entries = len(records)

    for entry, default_title, default_author in records:
        cand, status = _extract_kobo_json_item(
            entry,
            default_title=default_title,
            default_author=default_author,
        )
        if status == "ok" and cand is not None:
            candidates.append(cand)
        elif status == "bookmark":
            skipped_bookmarks += 1
        else:
            skipped_invalid += 1

    return ParsedImportFile(
        source="kobo_json",
        total_entries=total_entries,
        candidates=candidates,
        skipped_bookmarks=skipped_bookmarks,
        skipped_invalid=skipped_invalid,
    )


def _split_kobo_header_title_author(line: str) -> tuple[str, str]:
    cleaned = line.lstrip("\ufeff").strip()
    if not cleaned:
        return "", ""
    paren_match = _KINDLE_AUTHOR_PAREN_RE.match(cleaned)
    if paren_match:
        return paren_match.group("title").strip(), paren_match.group("author").strip()
    for sep in (" — ", " – ", " - "):
        if sep in cleaned:
            left, right = cleaned.rsplit(sep, 1)
            if left.strip() and right.strip():
                return left.strip(), right.strip()
    return cleaned, ""


def _parse_kobo_text(text: str) -> ParsedImportFile | None:
    """Detect and parse Kobo plain-text annotation exports.

    Returns ``None`` if the text does not match a recognized Kobo export structure.
    """
    has_kobo_banner = bool(_KOBO_TEXT_HEADER_RE.search(text))
    kv_keys_seen: set[str] = set()
    for line in text.split("\n"):
        kv = _KOBO_TEXT_KV_RE.match(line.strip())
        if kv:
            kv_keys_seen.add(kv.group("key").casefold())

    has_structured_kv = bool(
        kv_keys_seen.intersection({"highlight", "quote", "text"})
        and kv_keys_seen.intersection({"book", "title", "book title"})
    )
    if not has_kobo_banner and not has_structured_kv:
        return None

    # Split into sections by '---' if present, otherwise by blank lines.
    if _KOBO_TEXT_SEPARATOR_RE.search(text):
        raw_blocks = _KOBO_TEXT_SEPARATOR_RE.split(text)
    else:
        raw_blocks = re.split(r"\n\s*\n+", text)

    default_title = ""
    default_author = ""
    candidates: list[ParsedQuoteCandidate] = []
    skipped_bookmarks = 0
    skipped_invalid = 0
    total_entries = 0

    for block in raw_blocks:
        lines = [line.strip() for line in block.strip().split("\n") if line.strip()]
        if not lines:
            continue

        # Strip optional Kobo banner line at the top of a block.
        if _KOBO_TEXT_HEADER_RE.match(lines[0]):
            lines = lines[1:]
            if not lines:
                continue

        fields: dict[str, list[str]] = {}
        unlabeled: list[str] = []
        last_field: str | None = None

        for line in lines:
            kv = _KOBO_TEXT_KV_RE.match(line)
            if kv:
                raw_key = kv.group("key").casefold()
                val = kv.group("val").strip()
                if raw_key in {"book", "title", "book title"}:
                    key = "title"
                elif raw_key in {"author", "book author", "by"}:
                    key = "author"
                elif raw_key in {"highlight", "quote", "text"}:
                    key = "highlight"
                elif raw_key in {"note", "annotation"}:
                    key = "note"
                elif raw_key in {"chapter", "section"}:
                    key = "chapter"
                elif raw_key in {"page"}:
                    key = "page"
                elif raw_key in {"progress", "percent"}:
                    key = "progress"
                elif raw_key in {"location"}:
                    key = "location"
                else:
                    key = "tags"
                fields.setdefault(key, []).append(val)
                last_field = key
            else:
                if last_field in {"highlight", "note"}:
                    fields[last_field].append(line)
                else:
                    unlabeled.append(line)

        # Header-only block setting book title & author for subsequent blocks.
        if "highlight" not in fields and not unlabeled:
            if "title" in fields:
                t, a = _split_kobo_header_title_author(fields["title"][0])
                default_title = t or default_title
                if a and "author" not in fields:
                    default_author = a
            if "author" in fields:
                default_author = fields["author"][0]
            continue

        # In banner-style Kobo text exports, the first non-KV block before any
        # highlights can be a book header ("Title (Author)" or "Title\nBy Author").
        if (
            has_kobo_banner
            and not default_title
            and "highlight" not in fields
            and not fields.get("note")
            and len(unlabeled) <= 2
            and not candidates
        ):
            t, a = _split_kobo_header_title_author(unlabeled[0])
            if t:
                default_title = t
            if a:
                default_author = a
            if len(unlabeled) == 2:
                by_match = _KOBO_TEXT_BY_AUTHOR_RE.match(unlabeled[1])
                default_author = (
                    by_match.group("author").strip() if by_match else unlabeled[1]
                )
            continue

        total_entries += 1
        block_title = fields["title"][0] if "title" in fields else default_title
        block_author = fields["author"][0] if "author" in fields else default_author
        if "title" in fields and not block_author:
            t, a = _split_kobo_header_title_author(block_title)
            block_title, block_author = t, a
        if block_title and not default_title:
            default_title = block_title
        if block_author and not default_author:
            default_author = block_author

        raw_highlight = (
            "\n".join(fields["highlight"])
            if "highlight" in fields
            else "\n".join(unlabeled)
        )
        quote_text = normalize_quote_text(raw_highlight)
        if not quote_text:
            skipped_bookmarks += 1
            continue
        if not block_title:
            skipped_invalid += 1
            continue

        note = normalize_quote_text("\n".join(fields.get("note", [])))
        chapter = fields["chapter"][0] if "chapter" in fields else None
        page = fields["page"][0] if "page" in fields else None
        progress = fields["progress"][0] if "progress" in fields else None
        if not chapter and not page and not progress and "location" in fields:
            loc_str = fields["location"][0]
            if loc_str.endswith("%"):
                progress = loc_str
            elif _KINDLE_RANGE_NUMS_RE.match(loc_str):
                page = loc_str
            else:
                chapter = loc_str

        loc_type, loc_val = _resolve_kobo_location(
            chapter=chapter,
            page=page,
            progress=progress,
        )
        tags = _parse_comma_tags(",".join(fields.get("tags", [])))
        candidates.append(
            ParsedQuoteCandidate(
                book_title=block_title,
                book_author=block_author,
                quote_text=quote_text,
                location_type=loc_type,
                location_value=loc_val,
                note=note,
                tags=tags,
            )
        )

    return ParsedImportFile(
        source="kobo_text",
        total_entries=total_entries,
        candidates=candidates,
        skipped_bookmarks=skipped_bookmarks,
        skipped_invalid=skipped_invalid,
    )


def parse_quote_import_bytes(content: bytes) -> ParsedImportFile:
    """Detect format and parse Kindle, Readwise CSV, or Kobo highlight bytes."""
    if not content:
        raise ValueError(
            "Uploaded file is empty. Upload a Kindle My Clippings.txt, Readwise CSV, "
            "or Kobo export file."
        )
    if len(content) > MAX_QUOTE_IMPORT_BYTES:
        raise ValueError("File is larger than 10 MB.")

    if content.startswith(_SQLITE_MAGIC_HEADER):
        parsed = _parse_kobo_sqlite_bytes(content)
        parsed.candidates = _apply_action_tags(parsed.candidates)
        return parsed

    text = _decode_upload_text(content)
    readwise_cols = _detect_readwise_csv_headers(text)
    if readwise_cols is not None:
        parsed = _parse_readwise_csv(text, readwise_cols)
        parsed.candidates = _apply_action_tags(parsed.candidates)
        return parsed

    if _KINDLE_SEPARATOR_RE.search(text):
        parsed = _parse_kindle_clippings(text)
        parsed.candidates = _apply_action_tags(parsed.candidates)
        return parsed

    # Checked after Kindle, whose book titles may also start with "[".
    if text.lstrip().startswith(("{", "[")):
        parsed = _parse_kobo_json(text)
        parsed.candidates = _apply_action_tags(parsed.candidates)
        return parsed

    kobo_text = _parse_kobo_text(text)
    if kobo_text is not None:
        kobo_text.candidates = _apply_action_tags(kobo_text.candidates)
        return kobo_text

    raise ValueError(
        "Unrecognized highlights file. Upload a Kindle My Clippings.txt file, a "
        "Readwise CSV export, or a Kobo SQLite, text, or JSON export."
    )


def _match_read_for_book(
    title: str,
    author: str,
    exact_by_identity: dict[str, list[dict[str, Any]]],
    match_index: Any,
    row_lookup: AsymmetricIdentityLookup,
) -> dict[str, Any] | None:
    ident = book_identity(title, author)
    exact_matches = exact_by_identity.get(ident)
    if exact_matches:
        return exact_matches[0] if len(exact_matches) == 1 else None

    probe = {"title": title, "author": author}
    if not match_index.matches(probe):
        return None
    matches = [row for row in row_lookup.matching_rows(probe) if isinstance(row, dict)]
    if not matches:
        return None
    identity_matches = [
        row
        for row in matches
        if book_identity_matches(
            title, author, row.get("title", ""), row.get("author", "")
        )
    ]
    if len(identity_matches) == 1:
        return identity_matches[0]
    if len(identity_matches) > 1:
        return None
    return matches[0] if len(matches) == 1 else None


def _plan_quote_import(
    con: sqlite3.Connection,
    parsed: ParsedImportFile,
) -> tuple[list[_PlannedQuoteOp], dict[str, Any]]:
    read_rows = [
        dict(row)
        for row in con.execute(
            "SELECT id, title, author, additional_authors FROM reads ORDER BY id ASC"
        ).fetchall()
    ]
    exact_by_identity: dict[str, list[dict[str, Any]]] = {}
    for row in read_rows:
        ident = book_identity(row.get("title", ""), row.get("author", ""))
        exact_by_identity.setdefault(ident, []).append(row)
    match_index = book_identity_match_index(read_rows)
    row_lookup = AsymmetricIdentityLookup.from_rows(read_rows)

    book_match_cache: dict[tuple[str, str], dict[str, Any] | None] = {}
    matched_candidates: list[tuple[dict[str, Any], ParsedQuoteCandidate]] = []
    unmatched_book_counts: dict[tuple[str, str], dict[str, Any]] = {}
    unmatched_quotes = 0
    skipped_invalid = parsed.skipped_invalid

    for candidate in parsed.candidates:
        cache_key = (candidate.book_title, candidate.book_author)
        if cache_key not in book_match_cache:
            book_match_cache[cache_key] = _match_read_for_book(
                candidate.book_title,
                candidate.book_author,
                exact_by_identity,
                match_index,
                row_lookup,
            )
        matched_read = book_match_cache[cache_key]
        if matched_read is None:
            unmatched_quotes += 1
            unmatched_key = (
                candidate.book_title.casefold(),
                candidate.book_author.casefold(),
            )
            entry = unmatched_book_counts.get(unmatched_key)
            if entry is None:
                unmatched_book_counts[unmatched_key] = {
                    "title": candidate.book_title,
                    "author": candidate.book_author,
                    "quote_count": 1,
                }
            else:
                entry["quote_count"] = int(entry["quote_count"]) + 1
            continue
        matched_candidates.append((matched_read, candidate))

    matched_read_ids = sorted({int(read_row["id"]) for read_row, _ in matched_candidates})
    existing_quotes_by_read: dict[int, dict[tuple[str, str, str], dict[str, Any]]] = {}
    if matched_read_ids:
        placeholders = ",".join("?" for _ in matched_read_ids)
        rows = con.execute(
            "SELECT id, read_id, quote_text, location_type, location_value, note, tags "
            f"FROM book_quotes WHERE read_id IN ({placeholders}) ORDER BY id ASC",
            matched_read_ids,
        ).fetchall()
        for row in rows:
            row_dict = dict(row)
            rid = int(row_dict["read_id"])
            qkey = _quote_dedupe_key(row_dict)
            existing_quotes_by_read.setdefault(rid, {}).setdefault(qkey, row_dict)

    pending_new_by_read: dict[int, dict[tuple[str, str, str], _PlannedQuoteOp]] = {}
    ops: list[_PlannedQuoteOp] = []
    ready_to_import = 0
    duplicates = 0
    notes_merged = 0
    matched_books_set: set[int] = set()

    for read_row, candidate in matched_candidates:
        try:
            clean_text = validate_quote_text(candidate.quote_text)
            loc_type, loc_val = validate_quote_location(
                candidate.location_type, candidate.location_value
            )
            clean_note = validate_quote_note(candidate.note)
            clean_tags = validate_quote_tags(candidate.tags)
        except ValueError:
            skipped_invalid += 1
            continue

        read_id = int(read_row["id"])
        book_title = str(read_row.get("title") or candidate.book_title)
        book_author = str(read_row.get("author") or candidate.book_author)
        matched_books_set.add(read_id)

        qkey = _quote_dedupe_key(
            {
                "quote_text": clean_text,
                "location_type": loc_type,
                "location_value": loc_val,
            }
        )

        existing_for_read = existing_quotes_by_read.setdefault(read_id, {})
        existing_row = existing_for_read.get(qkey)
        if existing_row is not None:
            current_note = str(existing_row.get("note") or "")
            merged_note = _merge_notes(current_note, clean_note)
            note_changed = (
                merged_note != current_note
                and len(merged_note) <= MAX_BOOK_QUOTE_NOTE_LENGTH
            )
            effective_note = merged_note if note_changed else current_note

            current_tags = parse_stored_quote_tags(existing_row.get("tags"))
            merged_tags = _merge_quote_tags(current_tags, clean_tags)
            tags_changed = merged_tags != current_tags

            if note_changed or tags_changed:
                existing_row["note"] = effective_note
                existing_row["tags"] = json.dumps(merged_tags, ensure_ascii=False)
                notes_merged += 1
                ops.append(
                    _PlannedQuoteOp(
                        read_id=read_id,
                        book_title=book_title,
                        book_author=book_author,
                        quote_text=clean_text,
                        location_type=loc_type,
                        location_value=loc_val,
                        note=effective_note,
                        tags=merged_tags,
                        action="merge_note",
                        existing_quote_id=int(existing_row["id"]),
                    )
                )
            else:
                duplicates += 1
                ops.append(
                    _PlannedQuoteOp(
                        read_id=read_id,
                        book_title=book_title,
                        book_author=book_author,
                        quote_text=clean_text,
                        location_type=loc_type,
                        location_value=loc_val,
                        note=current_note,
                        tags=current_tags,
                        action="duplicate",
                        existing_quote_id=int(existing_row["id"]),
                    )
                )
            continue

        pending_for_read = pending_new_by_read.setdefault(read_id, {})
        pending_op = pending_for_read.get(qkey)
        if pending_op is not None:
            merged_note = _merge_notes(pending_op.note, clean_note)
            if (
                merged_note != pending_op.note
                and len(merged_note) <= MAX_BOOK_QUOTE_NOTE_LENGTH
            ):
                pending_op.note = merged_note
            pending_op.tags = _merge_quote_tags(pending_op.tags, clean_tags)
            duplicates += 1
            ops.append(
                _PlannedQuoteOp(
                    read_id=read_id,
                    book_title=book_title,
                    book_author=book_author,
                    quote_text=clean_text,
                    location_type=loc_type,
                    location_value=loc_val,
                    note=pending_op.note,
                    tags=list(pending_op.tags),
                    action="duplicate",
                )
            )
            continue

        new_op = _PlannedQuoteOp(
            read_id=read_id,
            book_title=book_title,
            book_author=book_author,
            quote_text=clean_text,
            location_type=loc_type,
            location_value=loc_val,
            note=clean_note,
            tags=clean_tags,
            action="import",
        )
        pending_for_read[qkey] = new_op
        ready_to_import += 1
        ops.append(new_op)

    all_unmatched = sorted(
        unmatched_book_counts.values(),
        key=lambda item: (-int(item["quote_count"]), str(item["title"]).casefold()),
    )
    unmatched_books = all_unmatched[:MAX_UNMATCHED_BOOKS]
    truncated_unmatched_books = max(0, len(all_unmatched) - len(unmatched_books))

    preview_items = [
        {
            "read_id": op.read_id,
            "book_title": op.book_title,
            "book_author": op.book_author,
            "quote_text": op.quote_text,
            "location_type": op.location_type,
            "location_value": op.location_value,
            "note": op.note,
            "tags": op.tags,
            "action": op.action,
        }
        for op in ops[:MAX_PREVIEW_ITEMS]
    ]
    truncated_items = max(0, len(ops) - len(preview_items))

    diagnostics: dict[str, Any] = {
        "source": parsed.source,
        "total_entries": parsed.total_entries,
        "matched_books": len(matched_books_set),
        "ready_to_import": ready_to_import,
        "duplicates": duplicates,
        "notes_merged": notes_merged,
        "skipped_bookmarks": parsed.skipped_bookmarks,
        "skipped_invalid": skipped_invalid,
        "unmatched_quotes": unmatched_quotes,
        "unmatched_books": unmatched_books,
        "truncated_unmatched_books": truncated_unmatched_books,
        "items": preview_items,
        "truncated_items": truncated_items,
    }
    return ops, diagnostics


def preview_quote_import(content: bytes) -> dict[str, Any]:
    """Parse and preview a Kindle clippings or Readwise CSV upload without writing."""
    parsed = parse_quote_import_bytes(content)
    with connect() as con:
        _, diagnostics = _plan_quote_import(con, parsed)
    return diagnostics


def commit_quote_import(content: bytes) -> dict[str, Any]:
    """Parse, deduplicate, and commit matched quotes inside a single SQLite transaction."""
    parsed = parse_quote_import_bytes(content)
    with transaction() as con:
        ops, diagnostics = _plan_quote_import(con, parsed)
        inserted = 0
        merged_count = 0
        updated_read_ids: set[int] = set()

        for op in ops:
            tags_json = json.dumps(op.tags, ensure_ascii=False)
            if op.action == "import":
                con.execute(
                    "INSERT INTO book_quotes "
                    "(read_id, quote_text, location_type, location_value, note, tags) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        op.read_id,
                        op.quote_text,
                        op.location_type,
                        op.location_value,
                        op.note,
                        tags_json,
                    ),
                )
                inserted += 1
                updated_read_ids.add(op.read_id)
            elif op.action == "merge_note" and op.existing_quote_id is not None:
                con.execute(
                    "UPDATE book_quotes SET note=?, tags=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (op.note, tags_json, op.existing_quote_id),
                )
                merged_count += 1
                updated_read_ids.add(op.read_id)

    return {
        "source": diagnostics["source"],
        "total_entries": diagnostics["total_entries"],
        "matched_books": diagnostics["matched_books"],
        "imported": inserted,
        "notes_merged": merged_count,
        "duplicates": diagnostics["duplicates"],
        "skipped_bookmarks": diagnostics["skipped_bookmarks"],
        "skipped_invalid": diagnostics["skipped_invalid"],
        "unmatched_quotes": diagnostics["unmatched_quotes"],
        "unmatched_books": diagnostics["unmatched_books"],
        "truncated_unmatched_books": diagnostics["truncated_unmatched_books"],
        "updated_read_ids": sorted(updated_read_ids),
    }
