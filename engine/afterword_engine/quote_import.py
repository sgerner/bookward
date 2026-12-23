"""Bulk quote importer for Kindle My Clippings.txt and Readwise CSV exports."""

from __future__ import annotations

import csv
import io
import re
import sqlite3
from dataclasses import dataclass
from typing import Any

from .book_quotes import (
    MAX_BOOK_QUOTE_NOTE_LENGTH,
    normalize_quote_text,
    validate_quote_location,
    validate_quote_note,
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

_KINDLE_SEPARATOR_RE = re.compile(r"(?m)^\s*={5,}\s*$")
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


@dataclass
class ParsedQuoteCandidate:
    """A single parsed highlight ready for book matching and validation."""

    book_title: str
    book_author: str
    quote_text: str
    location_type: str | None
    location_value: str | None
    note: str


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


def _decode_upload_text(content: bytes) -> str:
    if not content or not content.strip():
        raise ValueError(
            "Uploaded file is empty. Upload a Kindle My Clippings.txt or Readwise CSV file."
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
            "Uploaded file is empty. Upload a Kindle My Clippings.txt or Readwise CSV file."
        )
    return normalized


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


def parse_quote_import_bytes(content: bytes) -> ParsedImportFile:
    """Detect format and parse Kindle My Clippings.txt or Readwise CSV bytes."""
    text = _decode_upload_text(content)
    readwise_cols = _detect_readwise_csv_headers(text)
    if readwise_cols is not None:
        return _parse_readwise_csv(text, readwise_cols)
    if _KINDLE_SEPARATOR_RE.search(text):
        return _parse_kindle_clippings(text)
    raise ValueError(
        "Unrecognized highlights file. Upload a Kindle My Clippings.txt file or a "
        "Readwise CSV export with Highlight and Book Title columns."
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
            "SELECT id, read_id, quote_text, location_type, location_value, note "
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
            if (
                merged_note != current_note
                and len(merged_note) <= MAX_BOOK_QUOTE_NOTE_LENGTH
            ):
                existing_row["note"] = merged_note
                notes_merged += 1
                ops.append(
                    _PlannedQuoteOp(
                        read_id=read_id,
                        book_title=book_title,
                        book_author=book_author,
                        quote_text=clean_text,
                        location_type=loc_type,
                        location_value=loc_val,
                        note=merged_note,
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
            if op.action == "import":
                con.execute(
                    "INSERT INTO book_quotes "
                    "(read_id, quote_text, location_type, location_value, note) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (
                        op.read_id,
                        op.quote_text,
                        op.location_type,
                        op.location_value,
                        op.note,
                    ),
                )
                inserted += 1
                updated_read_ids.add(op.read_id)
            elif op.action == "merge_note" and op.existing_quote_id is not None:
                con.execute(
                    "UPDATE book_quotes SET note=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (op.note, op.existing_quote_id),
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
