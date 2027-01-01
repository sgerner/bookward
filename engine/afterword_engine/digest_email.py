"""HTML part of the weekly digest email.

Mail clients ignore most modern CSS, so the layout uses presentation tables and
inline styles. The ``<style>`` block only adds dark mode where it is supported.
Every value that comes from a book, quote or setting is untrusted and escaped.
"""

from __future__ import annotations

import textwrap
from collections.abc import Mapping, Sequence
from datetime import date
from html import escape

from .covers import _clean_metadata_text, is_weak_cover_url, safe_cover_url
from .recommendation_filters import (
    _classify_release_status,
    _parse_release_date_sort_parts,
)

_SERIF = "font-family:Georgia,'Times New Roman',serif;"
_SANS = "font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;"
_TABLE = '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"'
_FEATURED_SYNOPSIS_CHARS = 360
_SYNOPSIS_CHARS = 210
_MAX_GENRES = 3

_DARK_CSS = """
@media (prefers-color-scheme: dark) {
  .page { background-color: #131120 !important; }
  .card { background-color: #1f1b33 !important; border-color: #383154 !important; }
  .ink { color: #f5f2ff !important; }
  .muted { color: #b9b2d1 !important; }
  .accent { color: #c3b8ff !important; }
  .warning { color: #ffc98a !important; }
}
"""


def _shorten(text: str, limit: int) -> str:
    short = textwrap.shorten(text, limit, placeholder="…")
    return short.rstrip(" .…") + "…" if short.endswith("…") else short


def _release_label(book: Mapping[str, object]) -> str:
    release_date, date_kind = book.get("release_date"), book.get("date_kind")
    parts = _parse_release_date_sort_parts(release_date, date_kind)
    if parts is None:
        return ""
    year, month, day = parts
    if month is None:
        label = str(year)
    elif day is None:
        label = f"{date(year, month, 1):%b} {year}"
    else:
        label = f"{date(year, month, day):%b} {day}, {year}"
    status = _classify_release_status(release_date, date_kind)
    prefix = {"upcoming": "Coming ", "published": "Published "}.get(status or "", "")
    return prefix + label


def _details(book: Mapping[str, object]) -> str:
    genres = book.get("genres")
    names = [str(genre).strip() for genre in genres] if isinstance(genres, list) else []
    parts = [name for name in names if name][:_MAX_GENRES]
    if release := _release_label(book):
        parts.append(release)
    pages = book.get("page_count")
    if isinstance(pages, int) and pages > 0:
        parts.append(f"{pages:,} pages")
    return " · ".join(parts)


def _cover(book: Mapping[str, object], link: str, width: int) -> str:
    title = str(book["title"])
    raw_url = book.get("cover_url")
    url = (
        ""
        if is_weak_cover_url(raw_url)
        else safe_cover_url(raw_url, str(book.get("source_url") or ""))
    )
    if url:
        return (
            f'<a href="{escape(link)}" style="text-decoration:none;">'
            f'<img src="{escape(url)}" width="{width}" alt="Cover of {escape(title)}" '
            f'style="display:block;width:{width}px;height:auto;border:0;border-radius:6px;'
            f'{_SANS}font-size:12px;color:#8a7dff;"></a>'
        )
    # No artwork: set the title as a small typographic cover instead.
    return (
        f'<table role="presentation" width="{width}" cellpadding="0" cellspacing="0" border="0">'
        f'<tr><td height="{width * 3 // 2}" align="center" valign="middle" aria-hidden="true" '
        f'bgcolor="#5c50c9" style="background-color:#5c50c9;border-radius:6px;padding:8px;'
        f"{_SERIF}font-size:{13 if width < 100 else 16}px;line-height:1.25;color:#ffffff;"
        f'word-break:break-word;">{escape(_shorten(title, 48))}</td></tr></table>'
    )


def _book_card(book: Mapping[str, object], link: str, *, featured: bool) -> str:
    cover_width = 124 if featured else 84
    synopsis = _shorten(
        _clean_metadata_text(book.get("description")),
        _FEATURED_SYNOPSIS_CHARS if featured else _SYNOPSIS_CHARS,
    )
    eyebrow = (
        f'<p class="accent" style="margin:0 0 8px;{_SANS}font-size:13px;font-weight:700;color:#5a45c7;">Start here</p>'
        if featured
        else ""
    )
    details = _details(book)
    details_html = (
        f'<p class="muted" style="margin:8px 0 0;{_SANS}font-size:13px;line-height:1.45;color:#625c78;">{escape(details)}</p>'
        if details
        else ""
    )
    synopsis_html = (
        f'<p class="ink" style="margin:16px 0 0;{_SANS}font-size:15px;line-height:1.55;color:#37314d;">{escape(synopsis)}</p>'
        if synopsis
        else ""
    )
    reason = str(book.get("reason") or "")
    reason_html = (
        f'<p class="accent" style="margin:14px 0 0;{_SANS}font-size:14px;line-height:1.45;font-weight:600;color:#5a45c7;">{escape(reason)}</p>'
        if reason
        else ""
    )
    raw_labels = book.get("labels")
    labels = (
        [text for value in raw_labels if (text := str(value).strip())]
        if isinstance(raw_labels, (list, tuple))
        else []
    )
    labels_html = (
        f'<p class="accent" style="margin:8px 0 0;{_SANS}font-size:13px;line-height:1.45;font-weight:600;color:#5a45c7;">'
        f'Labels: {escape(", ".join(labels))}</p>'
        if labels
        else ""
    )
    warnings = book.get("warnings")
    warnings_html = (
        f'<p class="warning" style="margin:8px 0 0;{_SANS}font-size:13px;line-height:1.45;color:#8a4a00;">'
        f'Content warnings: {escape(", ".join(warnings))}</p>'
        if isinstance(warnings, list) and warnings
        else ""
    )
    score = float(str(book["score"]))
    return (
        f'<tr><td style="padding:0 0 14px;">{_TABLE} class="card" bgcolor="#ffffff" '
        'style="background-color:#ffffff;border:1px solid #e0dcee;border-radius:14px;">'
        f'<tr><td style="padding:20px;">{_TABLE}><tr>'
        f'<td width="{cover_width}" valign="top" style="width:{cover_width}px;">{_cover(book, link, cover_width)}</td>'
        '<td valign="top" style="padding-left:18px;">'
        f"{eyebrow}"
        f'<h2 style="margin:0;{_SERIF}font-size:{26 if featured else 20}px;line-height:1.2;font-weight:700;word-break:break-word;">'
        f'<a class="ink" href="{escape(link)}" style="color:#211a3d;text-decoration:none;">{escape(str(book["title"]))}</a></h2>'
        f'<p class="ink" style="margin:6px 0 0;{_SANS}font-size:15px;line-height:1.4;color:#37314d;">{escape(str(book["author"]))}</p>'
        f"{details_html}"
        f'<p class="muted" style="margin:8px 0 0;{_SANS}font-size:13px;line-height:1.45;color:#625c78;">'
        f'Ranking score <strong class="ink" style="color:#211a3d;">{score:.0f}</strong></p>'
        f"</td></tr></table>{synopsis_html}{reason_html}{labels_html}{warnings_html}</td></tr></table></td></tr>"
    )


def _button(label: str, link: str) -> str:
    return (
        '<table role="presentation" cellpadding="0" cellspacing="0" border="0"><tr>'
        '<td bgcolor="#ffc46b" style="background-color:#ffc46b;border-radius:10px;">'
        f'<a href="{escape(link)}" style="display:inline-block;padding:14px 24px;{_SANS}'
        f'font-size:16px;font-weight:700;color:#211a3d;text-decoration:none;">{escape(label)}</a>'
        "</td></tr></table>"
    )


def _quote_block(text: str, attribution: str, note: str) -> str:
    attribution_html = (
        f'<p class="muted" style="margin:12px 0 0;{_SANS}font-size:14px;line-height:1.45;color:#625c78;">{escape(attribution)}</p>'
        if attribution
        else ""
    )
    note_html = (
        f'<p class="muted" style="margin:8px 0 0;{_SANS}font-size:14px;line-height:1.45;color:#625c78;">Note: {escape(note)}</p>'
        if note
        else ""
    )
    return (
        '<tr><td style="padding:18px 20px 32px;">'
        f'<h2 class="accent" style="margin:0 0 10px;{_SANS}font-size:14px;font-weight:700;color:#5a45c7;">From your saved quotes</h2>'
        f'<p class="ink" style="margin:0;{_SERIF}font-size:21px;line-height:1.45;font-style:italic;color:#211a3d;">“{escape(text)}”</p>'
        f"{attribution_html}{note_html}</td></tr>"
    )


def _deadline_kind_label(deadline: Mapping[str, object]) -> str:
    kind = str(deadline.get("kind") or "")
    direction = str(deadline.get("direction") or "")
    if kind == "loan_due":
        return "Lent book due" if direction == "lent" else "Loan due"
    if kind == "hold_pickup":
        return "Hold pickup expires"
    if kind == "deferral_wakeup":
        return "Snoozed book wakes"
    return "Reading deadline"


def _deadlines_block(deadlines: Sequence[Mapping[str, object]]) -> str:
    if not deadlines:
        return ""
    rows_html: list[str] = []
    for index, deadline in enumerate(deadlines):
        title = str(deadline.get("title") or "Untitled book")
        author = str(deadline.get("author") or "")
        date_str = str(deadline.get("date") or "")
        overdue = bool(deadline.get("overdue"))
        counterparty = str(deadline.get("counterparty") or "").strip()
        kind_label = _deadline_kind_label(deadline)
        title_line = f"{title} — {author}" if author else title
        meta_parts = [kind_label]
        if date_str:
            meta_parts.append(date_str)
        if counterparty:
            meta_parts.append(counterparty)
        status_badge = (
            '<span class="warning" style="font-weight:700;color:#8a4a00;">OVERDUE · </span>'
            if overdue
            else ""
        )
        border = "border-top:1px solid #e0dcee;" if index > 0 else ""
        rows_html.append(
            f'<tr><td style="padding:10px 0;{border}">'
            f'<p class="ink" style="margin:0;{_SANS}font-size:15px;line-height:1.4;font-weight:600;color:#211a3d;word-break:break-word;">'
            f"{status_badge}{escape(title_line)}</p>"
            f'<p class="muted" style="margin:4px 0 0;{_SANS}font-size:13px;line-height:1.45;color:#625c78;">'
            f"{escape(' · '.join(meta_parts))}</p>"
            "</td></tr>"
        )
    return (
        f'<tr><td style="padding:0 0 14px;">{_TABLE} class="card" bgcolor="#ffffff" '
        'style="background-color:#ffffff;border:1px solid #e0dcee;border-radius:14px;">'
        f'<tr><td style="padding:20px;">'
        f'<h2 class="accent" style="margin:0 0 8px;{_SANS}font-size:14px;font-weight:700;color:#5a45c7;">Upcoming deadlines</h2>'
        f'{_TABLE}>{"".join(rows_html)}</table>'
        "</td></tr></table></td></tr>"
    )


def _anniversaries_block(anniversaries: Sequence[Mapping[str, object]]) -> str:
    if not anniversaries:
        return ""
    rows_html: list[str] = []
    for index, entry in enumerate(anniversaries):
        title = str(entry.get("title") or "Untitled book")
        author = str(entry.get("author") or "").strip()
        raw_years = entry.get("years_ago")
        years_ago = int(raw_years) if isinstance(raw_years, (int, float)) else 0
        read_at = str(entry.get("read_at") or "").strip()
        raw_rating = entry.get("rating")
        rating = float(raw_rating) if isinstance(raw_rating, (int, float)) else None
        excerpt = str(entry.get("review_excerpt") or "").strip()

        title_line = f"{title} — {author}" if author else title
        meta_parts: list[str] = []
        if years_ago > 0:
            meta_parts.append(f"{years_ago} year{'s' if years_ago != 1 else ''} ago")
        if read_at:
            meta_parts.append(read_at)
        if rating is not None:
            rating_str = f"{rating:g}/5"
            meta_parts.append(f"Rated {rating_str}")

        excerpt_html = (
            f'<p class="ink" style="margin:6px 0 0;{_SANS}font-size:13px;line-height:1.5;color:#37314d;word-break:break-word;">'
            f'“{escape(excerpt)}”</p>'
            if excerpt
            else ""
        )
        border = "border-top:1px solid #e0dcee;" if index > 0 else ""
        rows_html.append(
            f'<tr><td style="padding:10px 0;{border}">'
            f'<p class="ink" style="margin:0;{_SANS}font-size:15px;line-height:1.4;font-weight:600;color:#211a3d;word-break:break-word;">'
            f"{escape(title_line)}</p>"
            f'<p class="muted" style="margin:4px 0 0;{_SANS}font-size:13px;line-height:1.45;color:#625c78;">'
            f"{escape(' · '.join(meta_parts))}</p>"
            f"{excerpt_html}"
            "</td></tr>"
        )
    return (
        f'<tr><td style="padding:0 0 14px;">{_TABLE} class="card" bgcolor="#ffffff" '
        'style="background-color:#ffffff;border:1px solid #e0dcee;border-radius:14px;">'
        f'<tr><td style="padding:20px;">'
        f'<h2 class="accent" style="margin:0 0 8px;{_SANS}font-size:14px;font-weight:700;color:#5a45c7;">On this week in your reading history</h2>'
        f'{_TABLE}>{"".join(rows_html)}</table>'
        "</td></tr></table></td></tr>"
    )


def render_digest_email(
    *,
    heading: str,
    intro: str,
    period: str,
    button_label: str,
    link: str,
    books: Sequence[Mapping[str, object]] = (),
    quote: tuple[str, str, str] | None = None,
    deadlines: Sequence[Mapping[str, object]] = (),
    anniversaries: Sequence[Mapping[str, object]] = (),
) -> str:
    """Render the message. ``quote`` is ``(text, attribution, note)``."""

    cards = "".join(
        _book_card(book, link, featured=index == 0) for index, book in enumerate(books)
    )
    deadlines_html = _deadlines_block(deadlines)
    anniversaries_html = _anniversaries_block(anniversaries)
    quote_html = _quote_block(*quote) if quote else ""
    closing = (
        f'<tr><td align="center" style="padding:10px 0 28px;">{_button(button_label, link)}</td></tr>'
        if books or deadlines
        else ""
    )
    score_note = (
        "Ranking scores run from 0 to 100 and set the order of your picks. They are not percentages.<br>"
        if books
        else ""
    )
    period_html = (
        f'<td align="right" style="{_SANS}font-size:13px;color:#cfc8f5;">{escape(period)}</td>'
        if period
        else ""
    )
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<meta name="color-scheme" content="light dark">'
        '<meta name="supported-color-schemes" content="light dark">'
        f"<title>{escape(heading)}</title><style>{_DARK_CSS}</style></head>"
        '<body class="page" style="margin:0;padding:0;background-color:#f1eff8;">'
        # Inbox preview text.
        f'<div style="display:none;max-height:0;overflow:hidden;">{escape(intro)}</div>'
        f'{_TABLE} class="page" bgcolor="#f1eff8" style="background-color:#f1eff8;"><tr>'
        '<td align="center" style="padding:16px 10px;">'
        f'{_TABLE} style="max-width:600px;">'
        '<tr><td style="padding:0 0 14px;">'
        f'{_TABLE} bgcolor="#2b2163" style="background-color:#2b2163;'
        'background-image:linear-gradient(135deg,#2b2163 0%,#4a3aa8 65%,#96448f 100%);border-radius:14px;">'
        f'<tr><td style="padding:24px 24px 30px;">{_TABLE}><tr>'
        f'<td style="{_SERIF}font-size:19px;font-weight:700;color:#ffffff;">Bookward</td>{period_html}</tr></table>'
        f'<h1 style="margin:34px 0 0;{_SERIF}font-size:34px;line-height:1.15;font-weight:700;color:#ffffff;">{escape(heading)}</h1>'
        f'<p style="margin:12px 0 24px;{_SANS}font-size:16px;line-height:1.5;color:#e6e1ff;">{escape(intro)}</p>'
        f"{_button(button_label, link)}</td></tr></table></td></tr>"
        f"{cards}{deadlines_html}{anniversaries_html}{closing}{quote_html}"
        f'<tr><td class="muted" align="center" style="padding:6px 20px 24px;{_SANS}font-size:12px;line-height:1.6;color:#625c78;">'
        f"{score_note}You get this email because weekly digests are set up in your Bookward settings."
        "</td></tr></table></td></tr></table></body></html>"
    )
