"""Stdlib Markdown and per-quote CSV export helpers for filtered book quotes."""

from __future__ import annotations

import csv
import io
import re
import unicodedata
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from typing import Any

from .book_quotes import format_quote_location, parse_stored_quote_tags
from .library_export import neutralize_csv_cell

ALLOWED_QUOTE_EXPORT_FORMATS: tuple[str, ...] = ("markdown", "csv")
_ALLOWED_QUOTE_EXPORT_FORMAT_SET = frozenset(ALLOWED_QUOTE_EXPORT_FORMATS)

QUOTE_EXPORT_FORMAT_MESSAGE = "Unsupported export format. Use 'markdown' or 'csv'."

QUOTE_EXPORT_CSV_HEADERS: tuple[str, ...] = (
    "Book Title",
    "Book Author",
    "Quote",
    "Note",
    "Location",
    "Tags",
    "Review State",
    "Created At",
)

_FILENAME_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")
_MAX_FILENAME_SLUG_LENGTH = 48


def validate_quote_export_format(raw: Any) -> str:
    """Validate and normalize the requested quote export format ('markdown' or 'csv')."""
    if not isinstance(raw, str):
        raise ValueError(QUOTE_EXPORT_FORMAT_MESSAGE)
    cleaned = raw.strip().lower()
    if cleaned not in _ALLOWED_QUOTE_EXPORT_FORMAT_SET:
        raise ValueError(QUOTE_EXPORT_FORMAT_MESSAGE)
    return cleaned


def _sanitize_filename_slug(value: str | None) -> str:
    """Return a strictly ASCII [a-z0-9-] slug suitable for Content-Disposition filenames."""
    if not value:
        return ""
    ascii_text = (
        unicodedata.normalize("NFKD", value)
        .encode("ascii", "ignore")
        .decode("ascii")
        .lower()
    )
    slug = _FILENAME_NON_ALNUM_RE.sub("-", ascii_text).strip("-")
    if len(slug) > _MAX_FILENAME_SLUG_LENGTH:
        slug = slug[:_MAX_FILENAME_SLUG_LENGTH].rstrip("-")
    return slug


def quote_export_filename(
    fmt: str,
    *,
    book_title: str | None = None,
    tag: str = "",
    review_state: str = "",
    q: str = "",
    now: datetime | None = None,
) -> str:
    """Build an ASCII-safe, UTC-dated attachment filename for a quote export."""
    validated_fmt = validate_quote_export_format(fmt)
    ext = "md" if validated_fmt == "markdown" else "csv"
    timestamp = (now or datetime.now(UTC)).astimezone(UTC)
    date_stamp = timestamp.strftime("%Y-%m-%d")

    context_slug = (
        _sanitize_filename_slug(book_title)
        or _sanitize_filename_slug(tag)
        or _sanitize_filename_slug(review_state)
        or _sanitize_filename_slug(q)
    )
    if context_slug:
        return f"bookward-quotes-{context_slug}-{date_stamp}.{ext}"
    return f"bookward-quotes-{date_stamp}.{ext}"


def _format_markdown_blockquote(text: str) -> str:
    """Render single- or multi-line quote text as a Markdown blockquote."""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    lines = normalized.split("\n")
    return "\n".join(f"> {line}" if line.strip() else ">" for line in lines)


def render_quotes_markdown(
    quotes: Iterable[Mapping[str, Any]],
    *,
    q: str = "",
    tag: str = "",
    review_state: str = "",
    book_title: str | None = None,
    book_author: str | None = None,
) -> str:
    """Render filtered quotes as a UTF-8 Markdown document grouped by book."""
    quote_list = list(quotes)
    lines: list[str] = []

    clean_book_title = (book_title or "").strip()
    clean_book_author = (book_author or "").strip()

    if clean_book_title:
        title_heading = (
            f"# {clean_book_title} — {clean_book_author}"
            if clean_book_author
            else f"# {clean_book_title}"
        )
        lines.append(title_heading)
    else:
        lines.append("# Bookward Quotes")

    filter_parts: list[str] = []
    if tag.strip():
        filter_parts.append(f"tag #{tag.strip()}")
    if review_state.strip():
        filter_parts.append(f"review state: {review_state.strip()}")
    if q.strip():
        filter_parts.append(f'search "{q.strip()}"')
    if filter_parts:
        lines.append("")
        lines.append(f"_Filtered by {' · '.join(filter_parts)}_")

    if not quote_list:
        lines.append("")
        lines.append("_No matching quotes._")
        return "\n".join(lines) + "\n"

    grouped: dict[tuple[str, str], list[Mapping[str, Any]]] = {}
    for quote in quote_list:
        title = str(quote.get("book_title") or clean_book_title or "Untitled Book").strip()
        author = str(quote.get("book_author") or clean_book_author or "").strip()
        key = (title, author)
        grouped.setdefault(key, []).append(quote)

    for (title, author), book_quotes in grouped.items():
        lines.append("")
        book_heading = f"## {title} — {author}" if author else f"## {title}"
        lines.append(book_heading)

        for quote in book_quotes:
            text = str(quote.get("quote_text") or "").strip()
            if not text:
                continue
            lines.append("")
            lines.append(_format_markdown_blockquote(text))

            location = format_quote_location(
                quote.get("location_type"),
                quote.get("location_value"),
            )
            note = str(quote.get("note") or "").replace("\r\n", "\n").replace("\r", "\n").strip()
            tags = parse_stored_quote_tags(quote.get("tags"))

            meta_lines: list[str] = []
            if location:
                meta_lines.append(f"- **Location:** {location}")
            if note:
                formatted_note = note.replace("\n", "\n  ")
                meta_lines.append(f"- **Note:** {formatted_note}")
            if tags:
                formatted_tags = " ".join(f"#{tag_item}" for tag_item in tags)
                meta_lines.append(f"- **Tags:** {formatted_tags}")

            if meta_lines:
                lines.append("")
                lines.extend(meta_lines)

    return "\n".join(lines) + "\n"


def render_quotes_csv(quotes: Iterable[Mapping[str, Any]]) -> str:
    """Render filtered quotes as a formula-safe UTF-8 RFC 4180 CSV (one row per quote)."""
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(QUOTE_EXPORT_CSV_HEADERS)

    for quote in quotes:
        book_title = str(quote.get("book_title") or "").strip()
        book_author = str(quote.get("book_author") or "").strip()
        quote_text = str(quote.get("quote_text") or "").strip()
        note = str(quote.get("note") or "").strip()
        location = format_quote_location(
            quote.get("location_type"),
            quote.get("location_value"),
        )
        tags = ", ".join(parse_stored_quote_tags(quote.get("tags")))
        raw_review_state = str(quote.get("review_state") or "active").strip().casefold()
        review_state = raw_review_state or "active"
        created_at = str(quote.get("created_at") or "").strip()

        row = (
            book_title,
            book_author,
            quote_text,
            note,
            location,
            tags,
            review_state,
            created_at,
        )
        writer.writerow([neutralize_csv_cell(cell) for cell in row])

    return buffer.getvalue()
