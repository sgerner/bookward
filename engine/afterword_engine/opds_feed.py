"""OPDS 1.2 Atom XML catalog and OpenSearch 1.1 serialization for Bookward.

Uses only Python's standard library (``xml.etree.ElementTree``) and reuses
the XML sanitization, RFC 3339 timestamp parsing, and ETag helpers from
:mod:`afterword_engine.atom_feed`.
"""

from __future__ import annotations

import hashlib
import xml.etree.ElementTree as ET
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from urllib.parse import urlparse

from .atom_feed import (
    ATOM_NAMESPACE,
    _EPOCH_FALLBACK,
    _format_rfc3339,
    _safe_http_url,
    _string_list,
    parse_atom_timestamp,
    sanitize_xml_text,
)

OPDS_NAVIGATION_LINK_TYPE = "application/atom+xml;profile=opds-catalog;kind=navigation"
OPDS_ACQUISITION_LINK_TYPE = "application/atom+xml;profile=opds-catalog;kind=acquisition"
OPENSEARCH_LINK_TYPE = "application/opensearchdescription+xml"

OPDS_NAVIGATION_MEDIA_TYPE = f"{OPDS_NAVIGATION_LINK_TYPE}; charset=utf-8"
OPDS_ACQUISITION_MEDIA_TYPE = f"{OPDS_ACQUISITION_LINK_TYPE}; charset=utf-8"
OPENSEARCH_MEDIA_TYPE = f"{OPENSEARCH_LINK_TYPE}; charset=utf-8"

OPDS_IMAGE_REL = "http://opds-spec.org/image"
OPDS_THUMBNAIL_REL = "http://opds-spec.org/image/thumbnail"
OPENSEARCH_NAMESPACE = "http://a9.com/-/spec/opensearch/1.1/"


@dataclass(frozen=True, slots=True)
class OpdsNavigationEntry:
    """Single subsection link entry in an OPDS 1.2 navigation feed."""

    entry_id: str
    title: str
    href: str
    link_type: str
    summary: str = ""
    updated: object | None = None


def _safe_opds_href(raw: object) -> str | None:
    """Allow safe root-relative paths or HTTP(S) URLs for internal OPDS links."""

    text = sanitize_xml_text(raw).strip()
    if not text:
        return None
    if text.startswith("/") and not text.startswith("//"):
        return text
    return _safe_http_url(text)


def _infer_image_media_type(url: str) -> str:
    path = urlparse(url).path.lower()
    if path.endswith(".png"):
        return "image/png"
    if path.endswith(".webp"):
        return "image/webp"
    if path.endswith(".gif"):
        return "image/gif"
    return "image/jpeg"


def _opds_entry_updated_datetime(item: Mapping[str, Any]) -> datetime | None:
    for field in (
        "saved_at",
        "read_at",
        "updated_at",
        "discovered_at",
        "created_at",
        "release_date",
    ):
        parsed = parse_atom_timestamp(item.get(field))
        if parsed is not None:
            return parsed
    return None


def _opds_entry_published_datetime(item: Mapping[str, Any]) -> datetime | None:
    for field in ("release_date", "read_at", "discovered_at", "created_at"):
        parsed = parse_atom_timestamp(item.get(field))
        if parsed is not None:
            return parsed
    return None


def _opds_entry_id(item: Mapping[str, Any], idx: int) -> str:
    candidate_id = item.get("candidate_id")
    if candidate_id is not None:
        return f"urn:bookward:candidate:{sanitize_xml_text(candidate_id).strip()}"

    read_id = item.get("read_id")
    if read_id is not None:
        return f"urn:bookward:read:{sanitize_xml_text(read_id).strip()}"

    raw_id = item.get("id")
    if raw_id is not None:
        kind = "read" if item.get("_opds_entry_kind") == "read" else "candidate"
        return f"urn:bookward:{kind}:{sanitize_xml_text(raw_id).strip()}"

    fallback_key = hashlib.sha256(
        f"{item.get('title', '')}\0{item.get('author', '')}\0{idx}".encode("utf-8")
    ).hexdigest()[:24]
    return f"urn:bookward:entry:{fallback_key}"


def _build_opds_entry_summary(item: Mapping[str, Any]) -> str:
    parts: list[str] = []
    meta_bits: list[str] = []

    author = sanitize_xml_text(item.get("author")).strip()
    if author:
        meta_bits.append(f"By {author}")

    score = item.get("score")
    if isinstance(score, (int, float)) and not isinstance(score, bool):
        pct = round(score * 100) if 0 <= score <= 1 else round(score)
        meta_bits.append(f"Match score: {pct}%")

    rating = item.get("rating")
    if isinstance(rating, (int, float)) and not isinstance(rating, bool) and rating > 0:
        rating_str = str(int(rating)) if float(rating).is_integer() else f"{float(rating):.1f}"
        meta_bits.append(f"Rating: {rating_str}/5")

    read_at = sanitize_xml_text(item.get("read_at")).strip()
    if read_at:
        meta_bits.append(f"Read: {read_at}")

    series_label = sanitize_xml_text(item.get("series_label")).strip()
    if series_label:
        meta_bits.append(f"Series: {series_label}")
    else:
        series_name = (
            sanitize_xml_text(item.get("series_name")).strip()
            or sanitize_xml_text(item.get("series")).strip()
        )
        if series_name:
            series_pos = (
                sanitize_xml_text(item.get("series_volume")).strip()
                or sanitize_xml_text(item.get("series_position")).strip()
            )
            meta_bits.append(
                f"Series: {series_name} #{series_pos}" if series_pos else f"Series: {series_name}"
            )

    page_count = item.get("page_count")
    if isinstance(page_count, int) and not isinstance(page_count, bool) and page_count > 0:
        meta_bits.append(f"{page_count} pages")

    release_date = sanitize_xml_text(item.get("release_date")).strip()
    if release_date:
        meta_bits.append(f"Release: {release_date}")

    source_name = sanitize_xml_text(item.get("source_name")).strip()
    if source_name:
        meta_bits.append(f"Source: {source_name}")

    if meta_bits:
        parts.append(" · ".join(meta_bits))

    reasons = _string_list(item.get("explanation")) or _string_list(item.get("reasons"))
    if reasons:
        parts.append("Why it matched: " + "; ".join(reasons[:4]))

    note = sanitize_xml_text(item.get("note")).strip()
    if note:
        parts.append(f"Note: {note}")

    review = sanitize_xml_text(item.get("review")).strip()
    if review:
        parts.append(review)

    description = sanitize_xml_text(item.get("description")).strip()
    if description:
        parts.append(description)

    return "\n\n".join(parts)


def _atom_tag(name: str) -> str:
    return f"{{{ATOM_NAMESPACE}}}{name}"


def _append_feed_links(
    feed_el: ET.Element,
    *,
    self_href: str | None,
    self_type: str,
    start_href: str | None,
    up_href: str | None = None,
    search_href: str | None = None,
) -> None:
    safe_self = _safe_opds_href(self_href)
    if safe_self:
        ET.SubElement(
            feed_el,
            _atom_tag("link"),
            {"rel": "self", "type": self_type, "href": safe_self},
        )
    safe_start = _safe_opds_href(start_href)
    if safe_start:
        ET.SubElement(
            feed_el,
            _atom_tag("link"),
            {"rel": "start", "type": OPDS_NAVIGATION_LINK_TYPE, "href": safe_start},
        )
    safe_up = _safe_opds_href(up_href)
    if safe_up:
        ET.SubElement(
            feed_el,
            _atom_tag("link"),
            {"rel": "up", "type": OPDS_NAVIGATION_LINK_TYPE, "href": safe_up},
        )
    safe_search = _safe_opds_href(search_href)
    if safe_search:
        ET.SubElement(
            feed_el,
            _atom_tag("link"),
            {
                "rel": "search",
                "type": OPENSEARCH_LINK_TYPE,
                "href": safe_search,
                "title": "Search Bookward",
            },
        )


def _serialize_atom_document(root: ET.Element) -> bytes:
    ET.register_namespace("", ATOM_NAMESPACE)
    ET.indent(root, space="  ")
    serialized = ET.tostring(root, encoding="unicode", xml_declaration=False)
    return f'<?xml version="1.0" encoding="UTF-8"?>\n{serialized}\n'.encode("utf-8")


def serialize_opds_navigation_feed(
    *,
    feed_id: str,
    title: str,
    subtitle: str,
    entries: Sequence[OpdsNavigationEntry],
    self_href: str | None = None,
    start_href: str | None = None,
    up_href: str | None = None,
    search_href: str | None = None,
    updated: object | None = None,
) -> bytes:
    """Serialize an OPDS 1.2 navigation feed into UTF-8 Atom XML."""

    feed_el = ET.Element(_atom_tag("feed"))

    id_el = ET.SubElement(feed_el, _atom_tag("id"))
    id_el.text = sanitize_xml_text(feed_id).strip() or "urn:bookward:opds:navigation"

    title_el = ET.SubElement(feed_el, _atom_tag("title"))
    title_el.text = sanitize_xml_text(title).strip() or "Bookward Catalog"

    clean_subtitle = sanitize_xml_text(subtitle).strip()
    if clean_subtitle:
        subtitle_el = ET.SubElement(feed_el, _atom_tag("subtitle"))
        subtitle_el.text = clean_subtitle

    entry_timestamps = [parse_atom_timestamp(entry.updated) for entry in entries]
    feed_updated = parse_atom_timestamp(updated) or max(
        (ts for ts in entry_timestamps if ts is not None),
        default=None,
    )
    updated_el = ET.SubElement(feed_el, _atom_tag("updated"))
    updated_el.text = (
        _format_rfc3339(feed_updated) if feed_updated is not None else _EPOCH_FALLBACK
    )

    _append_feed_links(
        feed_el,
        self_href=self_href,
        self_type=OPDS_NAVIGATION_LINK_TYPE,
        start_href=start_href,
        up_href=up_href,
        search_href=search_href,
    )

    generator_el = ET.SubElement(feed_el, _atom_tag("generator"))
    generator_el.text = "Bookward"

    for idx, entry in enumerate(entries):
        safe_href = _safe_opds_href(entry.href)
        if not safe_href:
            continue
        entry_el = ET.SubElement(feed_el, _atom_tag("entry"))

        entry_id_el = ET.SubElement(entry_el, _atom_tag("id"))
        entry_id_el.text = (
            sanitize_xml_text(entry.entry_id).strip() or f"urn:bookward:opds:nav:{idx}"
        )

        entry_title_el = ET.SubElement(entry_el, _atom_tag("title"))
        entry_title_el.text = sanitize_xml_text(entry.title).strip() or "Catalog section"

        entry_ts = entry_timestamps[idx] or feed_updated
        entry_updated_el = ET.SubElement(entry_el, _atom_tag("updated"))
        entry_updated_el.text = (
            _format_rfc3339(entry_ts) if entry_ts is not None else _EPOCH_FALLBACK
        )

        ET.SubElement(
            entry_el,
            _atom_tag("link"),
            {
                "rel": "subsection",
                "type": sanitize_xml_text(entry.link_type).strip() or OPDS_ACQUISITION_LINK_TYPE,
                "href": safe_href,
            },
        )

        clean_summary = sanitize_xml_text(entry.summary).strip()
        if clean_summary:
            content_el = ET.SubElement(entry_el, _atom_tag("content"), {"type": "text"})
            content_el.text = clean_summary

    return _serialize_atom_document(feed_el)


def serialize_opds_acquisition_feed(
    *,
    feed_id: str,
    title: str,
    subtitle: str,
    items: Sequence[Mapping[str, Any]],
    self_href: str | None = None,
    start_href: str | None = None,
    up_href: str | None = None,
    search_href: str | None = None,
) -> bytes:
    """Serialize book items into a UTF-8 OPDS 1.2 acquisition Atom XML document."""

    feed_el = ET.Element(_atom_tag("feed"))

    id_el = ET.SubElement(feed_el, _atom_tag("id"))
    id_el.text = sanitize_xml_text(feed_id).strip() or "urn:bookward:opds:acquisition"

    title_el = ET.SubElement(feed_el, _atom_tag("title"))
    title_el.text = sanitize_xml_text(title).strip() or "Bookward Catalog"

    clean_subtitle = sanitize_xml_text(subtitle).strip()
    if clean_subtitle:
        subtitle_el = ET.SubElement(feed_el, _atom_tag("subtitle"))
        subtitle_el.text = clean_subtitle

    entry_timestamps = [_opds_entry_updated_datetime(item) for item in items]
    latest_dt = max(
        (ts for ts in entry_timestamps if ts is not None),
        default=None,
    )
    updated_el = ET.SubElement(feed_el, _atom_tag("updated"))
    updated_el.text = _format_rfc3339(latest_dt) if latest_dt is not None else _EPOCH_FALLBACK

    _append_feed_links(
        feed_el,
        self_href=self_href,
        self_type=OPDS_ACQUISITION_LINK_TYPE,
        start_href=start_href,
        up_href=up_href,
        search_href=search_href,
    )

    generator_el = ET.SubElement(feed_el, _atom_tag("generator"))
    generator_el.text = "Bookward"

    for idx, item in enumerate(items):
        entry_el = ET.SubElement(feed_el, _atom_tag("entry"))

        entry_id_el = ET.SubElement(entry_el, _atom_tag("id"))
        entry_id_el.text = _opds_entry_id(item, idx)

        book_title = sanitize_xml_text(item.get("title")).strip() or "Untitled book"
        entry_title_el = ET.SubElement(entry_el, _atom_tag("title"))
        entry_title_el.text = book_title

        author_name = sanitize_xml_text(item.get("author")).strip() or "Unknown author"
        author_el = ET.SubElement(entry_el, _atom_tag("author"))
        author_name_el = ET.SubElement(author_el, _atom_tag("name"))
        author_name_el.text = author_name

        item_updated = entry_timestamps[idx] or latest_dt
        entry_updated_el = ET.SubElement(entry_el, _atom_tag("updated"))
        entry_updated_el.text = (
            _format_rfc3339(item_updated) if item_updated is not None else _EPOCH_FALLBACK
        )

        item_published = _opds_entry_published_datetime(item)
        if item_published is not None:
            entry_published_el = ET.SubElement(entry_el, _atom_tag("published"))
            entry_published_el.text = _format_rfc3339(item_published)

        link_url = _safe_http_url(item.get("source_url")) or _safe_http_url(item.get("url"))
        if link_url:
            ET.SubElement(
                entry_el,
                _atom_tag("link"),
                {"rel": "alternate", "type": "text/html", "href": link_url},
            )

        cover_url = _safe_http_url(item.get("cover_url"))
        if cover_url and (urlparse(cover_url).hostname or "").lower() == "placehold.co":
            cover_url = None
        if cover_url:
            cover_type = _infer_image_media_type(cover_url)
            ET.SubElement(
                entry_el,
                _atom_tag("link"),
                {"rel": OPDS_IMAGE_REL, "type": cover_type, "href": cover_url},
            )
            ET.SubElement(
                entry_el,
                _atom_tag("link"),
                {"rel": OPDS_THUMBNAIL_REL, "type": cover_type, "href": cover_url},
            )

        for genre in _string_list(item.get("genres")):
            ET.SubElement(entry_el, _atom_tag("category"), {"term": genre, "label": genre})

        summary_text = _build_opds_entry_summary(item)
        if summary_text:
            summary_el = ET.SubElement(entry_el, _atom_tag("summary"), {"type": "text"})
            summary_el.text = summary_text

    return _serialize_atom_document(feed_el)


def serialize_opensearch_description(
    *,
    search_template: str,
    short_name: str = "Bookward",
    description: str = "Search your Bookward catalog",
) -> bytes:
    """Serialize an OpenSearch 1.1 description XML document for OPDS clients."""

    safe_template = _safe_opds_href(search_template)
    if not safe_template:
        raise ValueError("OpenSearch template must be a safe path or HTTP(S) URL.")

    root = ET.Element("OpenSearchDescription", {"xmlns": OPENSEARCH_NAMESPACE})

    short_name_el = ET.SubElement(root, "ShortName")
    short_name_el.text = sanitize_xml_text(short_name).strip() or "Bookward"

    description_el = ET.SubElement(root, "Description")
    description_el.text = (
        sanitize_xml_text(description).strip() or "Search your Bookward catalog"
    )

    input_encoding_el = ET.SubElement(root, "InputEncoding")
    input_encoding_el.text = "UTF-8"

    output_encoding_el = ET.SubElement(root, "OutputEncoding")
    output_encoding_el.text = "UTF-8"

    ET.SubElement(
        root,
        "Url",
        {
            "type": OPDS_ACQUISITION_LINK_TYPE,
            "template": safe_template,
        },
    )

    ET.indent(root, space="  ")
    serialized = ET.tostring(root, encoding="unicode", xml_declaration=False)
    return f'<?xml version="1.0" encoding="UTF-8"?>\n{serialized}\n'.encode("utf-8")
