"""Atom 1.0 feed serialization and saved-view resolution for Bookward.

Uses only Python's standard library (``xml.etree.ElementTree``) to serialize
read-only Atom 1.0 XML feeds for Discover, Shortlist, and saved filter views.
"""

from __future__ import annotations

import hashlib
import math
import re
import xml.etree.ElementTree as ET
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urlparse

from .digest import is_digest_unsupported_semantic_preset
from .personal_tags import normalize_personal_tags, normalize_single_personal_tag

ATOM_NAMESPACE = "http://www.w3.org/2005/Atom"
ATOM_MEDIA_TYPE = "application/atom+xml; charset=utf-8"

# XML 1.0 forbids control characters below 0x20 except TAB (0x09), LF (0x0A),
# CR (0x0D), plus DEL (0x7F), UTF-16 surrogates, and U+FFFE/U+FFFF.
_XML_ILLEGAL_CHARS_RE = re.compile(
    r"[\x00-\x08\x0B\x0C\x0E-\x1F\x7F\uD800-\uDFFF\uFFFE\uFFFF]"
)
_EPOCH_FALLBACK = "1970-01-01T00:00:00Z"
_SHORTLIST_BACKEND_SORTS = frozenset({"score", "release_asc"})
_SHORTLIST_POST_SORTS = frozenset(
    {
        "custom",
        "oldest_saved",
        "newest_saved",
        "published_newest",
        "published_oldest",
        "shortest",
        "longest",
        "title",
        "author",
    }
)
_ISO_PUBLICATION_DATE_RE = re.compile(
    r"^(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?(?:$|[T\s])"
)


def sanitize_xml_text(raw: object) -> str:
    """Strip characters that are illegal in XML 1.0."""

    if raw is None:
        return ""
    return _XML_ILLEGAL_CHARS_RE.sub("", str(raw))


def _safe_http_url(raw: object) -> str | None:
    text = sanitize_xml_text(raw).strip()
    if not text:
        return None
    try:
        parsed = urlparse(text)
    except ValueError:
        return None
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        return None
    return text


def _format_rfc3339(value: datetime) -> str:
    if value.tzinfo is None:
        normalized = value.replace(tzinfo=UTC)
    else:
        normalized = value.astimezone(UTC)
    return normalized.strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_atom_timestamp(raw: object) -> datetime | None:
    """Parse common Bookward ISO/date strings into a UTC datetime."""

    if isinstance(raw, datetime):
        return raw.replace(tzinfo=UTC) if raw.tzinfo is None else raw.astimezone(UTC)
    if isinstance(raw, date):
        return datetime(raw.year, raw.month, raw.day, tzinfo=UTC)
    text = sanitize_xml_text(raw).strip()
    if not text:
        return None
    iso_candidate = text.replace(" ", "T")
    if iso_candidate.endswith(("Z", "z")):
        iso_candidate = iso_candidate[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(iso_candidate)
        return (
            parsed.replace(tzinfo=UTC)
            if parsed.tzinfo is None
            else parsed.astimezone(UTC)
        )
    except ValueError:
        pass
    year_month = re.fullmatch(r"(\d{4})-(\d{2})", text)
    if year_month:
        try:
            return datetime(int(year_month.group(1)), int(year_month.group(2)), 1, tzinfo=UTC)
        except ValueError:
            return None
    year_only = re.fullmatch(r"(\d{4})", text)
    if year_only:
        year_num = int(year_only.group(1))
        if 1000 <= year_num <= 2100:
            return datetime(year_num, 1, 1, tzinfo=UTC)
    return None


def _entry_updated_datetime(item: Mapping[str, Any]) -> datetime | None:
    for field in (
        "saved_at",
        "updated_at",
        "discovered_at",
        "created_at",
        "release_date",
    ):
        parsed = parse_atom_timestamp(item.get(field))
        if parsed is not None:
            return parsed
    return None


def _entry_published_datetime(item: Mapping[str, Any]) -> datetime | None:
    for field in ("release_date", "discovered_at", "created_at"):
        parsed = parse_atom_timestamp(item.get(field))
        if parsed is not None:
            return parsed
    return None


def _string_list(raw: Any) -> list[str]:
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        return []
    result: list[str] = []
    seen: set[str] = set()
    for entry in raw:
        cleaned = sanitize_xml_text(entry).strip()
        if not cleaned:
            continue
        key = cleaned.casefold()
        if key in seen:
            continue
        seen.add(key)
        result.append(cleaned)
    return result


def _build_entry_summary(item: Mapping[str, Any]) -> str:
    parts: list[str] = []
    author = sanitize_xml_text(item.get("author")).strip()
    meta_bits: list[str] = []
    if author:
        meta_bits.append(f"By {author}")
    score = item.get("score")
    if isinstance(score, (int, float)) and not isinstance(score, bool):
        pct = round(score * 100) if 0 <= score <= 1 else round(score)
        meta_bits.append(f"Match score: {pct}%")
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
    if isinstance(page_count, int) and page_count > 0:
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

    description = sanitize_xml_text(item.get("description")).strip()
    if description:
        parts.append(description)

    return "\n\n".join(parts)


def serialize_atom_feed(
    *,
    feed_id: str,
    title: str,
    subtitle: str,
    items: Sequence[Mapping[str, Any]],
    self_url: str | None = None,
    alternate_url: str | None = None,
) -> bytes:
    """Serialize recommendation items into a UTF-8 Atom 1.0 XML document."""

    ET.register_namespace("", ATOM_NAMESPACE)

    def _tag(name: str) -> str:
        return f"{{{ATOM_NAMESPACE}}}{name}"

    feed_el = ET.Element(_tag("feed"))

    id_el = ET.SubElement(feed_el, _tag("id"))
    id_el.text = sanitize_xml_text(feed_id).strip() or "urn:bookward:feed"

    title_el = ET.SubElement(feed_el, _tag("title"))
    title_el.text = sanitize_xml_text(title).strip() or "Bookward Feed"

    clean_subtitle = sanitize_xml_text(subtitle).strip()
    if clean_subtitle:
        subtitle_el = ET.SubElement(feed_el, _tag("subtitle"))
        subtitle_el.text = clean_subtitle

    entry_timestamps = [_entry_updated_datetime(item) for item in items]
    latest_dt = max(
        (ts for ts in entry_timestamps if ts is not None),
        default=None,
    )
    updated_el = ET.SubElement(feed_el, _tag("updated"))
    updated_el.text = (
        _format_rfc3339(latest_dt) if latest_dt is not None else _EPOCH_FALLBACK
    )

    safe_self = _safe_http_url(self_url)
    if safe_self:
        ET.SubElement(
            feed_el,
            _tag("link"),
            {"rel": "self", "type": "application/atom+xml", "href": safe_self},
        )
    safe_alt = _safe_http_url(alternate_url)
    if safe_alt:
        ET.SubElement(
            feed_el,
            _tag("link"),
            {"rel": "alternate", "type": "text/html", "href": safe_alt},
        )

    generator_el = ET.SubElement(feed_el, _tag("generator"))
    generator_el.text = "Bookward"

    for idx, item in enumerate(items):
        entry_el = ET.SubElement(feed_el, _tag("entry"))

        candidate_id = item.get("id")
        entry_id_el = ET.SubElement(entry_el, _tag("id"))
        if candidate_id is not None:
            entry_id_el.text = f"urn:bookward:candidate:{sanitize_xml_text(candidate_id).strip()}"
        else:
            fallback_key = hashlib.sha256(
                f"{item.get('title', '')}\0{item.get('author', '')}\0{idx}".encode("utf-8")
            ).hexdigest()[:24]
            entry_id_el.text = f"urn:bookward:entry:{fallback_key}"

        book_title = sanitize_xml_text(item.get("title")).strip() or "Untitled book"
        entry_title_el = ET.SubElement(entry_el, _tag("title"))
        entry_title_el.text = book_title

        author_name = sanitize_xml_text(item.get("author")).strip() or "Unknown author"
        author_el = ET.SubElement(entry_el, _tag("author"))
        author_name_el = ET.SubElement(author_el, _tag("name"))
        author_name_el.text = author_name

        item_updated = entry_timestamps[idx] or latest_dt
        entry_updated_el = ET.SubElement(entry_el, _tag("updated"))
        entry_updated_el.text = (
            _format_rfc3339(item_updated) if item_updated is not None else _EPOCH_FALLBACK
        )

        item_published = _entry_published_datetime(item)
        if item_published is not None:
            entry_published_el = ET.SubElement(entry_el, _tag("published"))
            entry_published_el.text = _format_rfc3339(item_published)

        link_url = _safe_http_url(item.get("source_url")) or _safe_http_url(item.get("url"))
        if link_url:
            ET.SubElement(
                entry_el,
                _tag("link"),
                {"rel": "alternate", "type": "text/html", "href": link_url},
            )

        for genre in _string_list(item.get("genres")):
            ET.SubElement(entry_el, _tag("category"), {"term": genre})

        summary_text = _build_entry_summary(item)
        if summary_text:
            summary_el = ET.SubElement(entry_el, _tag("summary"), {"type": "text"})
            summary_el.text = summary_text

    ET.indent(feed_el, space="  ")
    serialized = ET.tostring(feed_el, encoding="unicode", xml_declaration=False)
    return f'<?xml version="1.0" encoding="UTF-8"?>\n{serialized}\n'.encode("utf-8")


def compute_feed_etag(xml_bytes: bytes) -> str:
    """Compute a deterministic quoted ETag for serialized Atom XML."""

    digest = hashlib.sha256(xml_bytes).hexdigest()[:32]
    return f'"{digest}"'


def etag_matches(if_none_match: str | None, etag: str) -> bool:
    """Return True if an HTTP If-None-Match header matches ``etag``."""

    if not if_none_match:
        return False
    target = etag.strip()
    if target.startswith("W/"):
        target = target[2:].strip()
    for raw_part in if_none_match.split(","):
        candidate = raw_part.strip()
        if not candidate:
            continue
        if candidate == "*":
            return True
        if candidate.startswith("W/"):
            candidate = candidate[2:].strip()
        if candidate == target:
            return True
    return False


FEED_SUPPORTED_SAVED_VIEWS = frozenset({"discover", "saved"})


def is_feed_supported_saved_view(preset: Mapping[str, Any]) -> bool:
    """Return True if a saved filter preset is eligible for Atom/OPDS feeds."""

    preset_view = str(preset.get("view") or "").strip().lower()
    return preset_view in FEED_SUPPORTED_SAVED_VIEWS and not is_digest_unsupported_semantic_preset(
        preset
    )


def resolve_feed_saved_view(
    preset_id: str,
    presets: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Find a saved view preset by ID and reject unsupported views or semantic presets.

    Raises:
        LookupError: if no preset matches ``preset_id``.
        ValueError: if the matched preset targets an unsupported view or uses semantic search with a query.
    """

    clean_id = str(preset_id or "").strip()
    for item in presets:
        if str(item.get("id") or "").strip() == clean_id:
            preset_view = str(item.get("view") or "").strip().lower()
            if preset_view not in FEED_SUPPORTED_SAVED_VIEWS:
                raise ValueError(
                    "Atom feeds only support Discover and Shortlist saved views."
                )
            if is_digest_unsupported_semantic_preset(item):
                raise ValueError(
                    "Atom feeds do not support saved views with semantic search queries."
                )
            return dict(item)
    raise LookupError("Saved view not found.")


def matches_saved_view_tag_filters(
    item_tags: Sequence[object] | None,
    included_tags: Sequence[str],
    excluded_tags: Sequence[str],
) -> bool:
    """Return True when item_tags satisfy AND-included and NOT-excluded tag filters."""

    if not included_tags and not excluded_tags:
        return True
    normalized_item_tags = {
        str(tag).strip().casefold()
        for tag in (item_tags or [])
        if str(tag).strip()
    }
    if included_tags and not all(
        tag.casefold() in normalized_item_tags for tag in included_tags
    ):
        return False
    if excluded_tags and any(
        tag.casefold() in normalized_item_tags for tag in excluded_tags
    ):
        return False
    return True


def shortlist_post_sort_for_preset(preset: Mapping[str, Any]) -> str | None:
    """Return the normalized Shortlist-only sort order for a saved view, if any."""

    view = str(preset.get("view") or "discover").strip().lower()
    if view != "saved":
        return None
    raw_filters = preset.get("filters")
    filters = raw_filters if isinstance(raw_filters, Mapping) else {}
    sort_raw = str(filters.get("sort") or "").strip().lower()
    if sort_raw in _SHORTLIST_POST_SORTS:
        return sort_raw
    return None


def _numeric_score(item: Mapping[str, Any]) -> float:
    raw = item.get("score")
    if isinstance(raw, bool) or raw is None:
        return 0.0
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return 0.0
    return value if math.isfinite(value) else 0.0


def _normalize_shortlist_position(raw: object) -> int | None:
    if isinstance(raw, bool) or not isinstance(raw, int):
        return None
    return raw if raw >= 1 else None


def _normalize_page_count(raw: object) -> int | None:
    if isinstance(raw, bool) or not isinstance(raw, int):
        return None
    return raw if raw > 0 else None


def _parse_saved_at_timestamp(raw: object) -> float | None:
    if isinstance(raw, bool) or not isinstance(raw, (str, datetime, date)):
        return None
    parsed = parse_atom_timestamp(raw)
    if parsed is None:
        return None
    return parsed.timestamp()


def _parse_published_date_sort_key(raw: object) -> int | None:
    if isinstance(raw, datetime):
        if 1000 <= raw.year <= 2100:
            return raw.year * 10_000 + raw.month * 100 + raw.day
        return None
    if isinstance(raw, date):
        if 1000 <= raw.year <= 2100:
            return raw.year * 10_000 + raw.month * 100 + raw.day
        return None
    if not isinstance(raw, str):
        return None
    trimmed = raw.strip()
    if not trimmed:
        return None
    match = _ISO_PUBLICATION_DATE_RE.match(trimmed)
    if match:
        year = int(match.group(1))
        if not (1000 <= year <= 2100):
            return None
        month = int(match.group(2)) if match.group(2) else 0
        day = int(match.group(3)) if match.group(3) else 0
        if month != 0 and not (1 <= month <= 12):
            return None
        if day != 0:
            if month == 0:
                return None
            try:
                date(year, month, day)
            except ValueError:
                return None
        return year * 10_000 + month * 100 + day

    parsed = parse_atom_timestamp(trimmed)
    if parsed is None:
        try:
            parsed_rfc = parsedate_to_datetime(trimmed)
        except (TypeError, ValueError, IndexError):
            parsed_rfc = None
        if parsed_rfc is not None:
            parsed = (
                parsed_rfc.replace(tzinfo=UTC)
                if parsed_rfc.tzinfo is None
                else parsed_rfc.astimezone(UTC)
            )
    if parsed is None or not (1000 <= parsed.year <= 2100):
        return None
    return parsed.year * 10_000 + parsed.month * 100 + parsed.day


def sort_shortlist_feed_items(
    items: Sequence[dict[str, Any]],
    sort_order: str,
) -> list[dict[str, Any]]:
    """Sort Shortlist candidate dicts in Python for Shortlist-only sort orders.

    Matches the ordering, missing-value placement, and tie-breakers in
    ``src/lib/shortlist-picker.ts``.
    """

    normalized = str(sort_order or "").strip().lower()
    if normalized not in _SHORTLIST_POST_SORTS:
        return list(items)

    def _title_pair(item: Mapping[str, Any]) -> tuple[str, str]:
        title = str(item.get("title") or "")
        return (title.casefold(), title)

    def _author_pair(item: Mapping[str, Any]) -> tuple[str, str]:
        author = str(item.get("author") or "")
        return (author.casefold(), author)

    if normalized == "title":
        return sorted(items, key=_title_pair)

    if normalized == "author":
        return sorted(items, key=lambda item: (*_author_pair(item), *_title_pair(item)))

    if normalized == "custom":

        def _custom_key(item: Mapping[str, Any]) -> tuple[int, int, float, str, str]:
            pos = _normalize_shortlist_position(item.get("shortlist_position"))
            score = _numeric_score(item)
            title_norm, title = _title_pair(item)
            if pos is None:
                return (1, 0, -score, title_norm, title)
            return (0, pos, -score, title_norm, title)

        return sorted(items, key=_custom_key)

    if normalized in {"oldest_saved", "newest_saved"}:
        newest = normalized == "newest_saved"

        def _saved_at_key(item: Mapping[str, Any]) -> tuple[int, float, float, str, str]:
            ts = _parse_saved_at_timestamp(item.get("saved_at"))
            score = _numeric_score(item)
            title_norm, title = _title_pair(item)
            if ts is None:
                return (1, 0.0, -score, title_norm, title)
            return (0, -ts if newest else ts, -score, title_norm, title)

        return sorted(items, key=_saved_at_key)

    if normalized in {"published_newest", "published_oldest"}:
        newest = normalized == "published_newest"

        def _published_key(item: Mapping[str, Any]) -> tuple[int, int, float, str, str]:
            date_key = _parse_published_date_sort_key(item.get("release_date"))
            score = _numeric_score(item)
            title_norm, title = _title_pair(item)
            if date_key is None:
                return (1, 0, -score, title_norm, title)
            return (0, -date_key if newest else date_key, -score, title_norm, title)

        return sorted(items, key=_published_key)

    # shortest / longest
    longest = normalized == "longest"

    def _length_key(item: Mapping[str, Any]) -> tuple[int, int, float, str, str]:
        pages = _normalize_page_count(item.get("page_count"))
        score = _numeric_score(item)
        title_norm, title = _title_pair(item)
        if pages is None:
            return (1, 0, -score, title_norm, title)
        return (0, -pages if longest else pages, -score, title_norm, title)

    return sorted(items, key=_length_key)


def saved_view_query_kwargs(
    preset: Mapping[str, Any],
    *,
    limit: int,
) -> tuple[dict[str, Any], list[str], list[str]]:
    """Build ``tracked_recommendations_page`` kwargs and Shortlist included/excluded tag filters."""

    view = str(preset.get("view") or "discover").strip().lower()
    if view not in ("discover", "saved"):
        raise ValueError(
            "Atom feeds only support Discover and Shortlist saved views."
        )
    raw_filters = preset.get("filters")
    filters = raw_filters if isinstance(raw_filters, Mapping) else {}

    search_raw = str(filters.get("q") or "").strip()
    genres_raw = filters.get("genres")
    genre_raw = str(filters.get("genre") or "").strip()
    included_genres: list[str] = []
    seen_included_genres: set[str] = set()
    if isinstance(genres_raw, Sequence) and not isinstance(genres_raw, (str, bytes)):
        for item in genres_raw:
            cleaned = str(item).strip()
            lowered = cleaned.lower()
            if cleaned and lowered not in seen_included_genres:
                seen_included_genres.add(lowered)
                included_genres.append(cleaned)
    elif genre_raw:
        seen_included_genres.add(genre_raw.lower())
        included_genres.append(genre_raw)
    exclude_genres_raw = filters.get("exclude_genres")
    exclude_genres = (
        [
            str(g).strip()
            for g in exclude_genres_raw
            if str(g).strip() and str(g).strip().lower() not in seen_included_genres
        ]
        if isinstance(exclude_genres_raw, Sequence)
        and not isinstance(exclude_genres_raw, (str, bytes))
        else None
    )
    published_after_raw = filters.get("published_after")
    published_after = (
        int(published_after_raw)
        if isinstance(published_after_raw, int) and not isinstance(published_after_raw, bool)
        else None
    )
    published_before_raw = filters.get("published_before")
    published_before = (
        int(published_before_raw)
        if isinstance(published_before_raw, int) and not isinstance(published_before_raw, bool)
        else None
    )
    length_raw = str(filters.get("length") or "").strip().lower()
    series_mode_raw = str(filters.get("series_mode") or "").strip().lower()
    author_familiarity_raw = str(filters.get("author_familiarity") or "").strip().lower()
    release_status_raw = str(filters.get("release_status") or "").strip().lower()
    award_raw = str(filters.get("award") or "").strip()
    honor_level_raw = str(filters.get("honor_level") or "").strip().lower()
    source_id_raw = filters.get("source_id")
    source_id = (
        int(source_id_raw)
        if view == "discover"
        and isinstance(source_id_raw, int)
        and not isinstance(source_id_raw, bool)
        else None
    )
    sort_raw = str(filters.get("sort") or "").strip().lower()
    post_sort = shortlist_post_sort_for_preset(preset)
    query_sort: str | None
    if view == "saved":
        query_sort = sort_raw if sort_raw in _SHORTLIST_BACKEND_SORTS else "score"
    else:
        query_sort = sort_raw or None
    owned_only = bool(filters.get("owned_only")) if view == "saved" else False
    book_format_raw = str(filters.get("book_format") or "").strip().lower() if view == "saved" else ""
    challenge_raw = (
        str(filters.get("challenge_filter") or "").strip().lower()
        if view == "saved"
        else ""
    )
    included_tags: list[str] = []
    excluded_tags: list[str] = []
    if view == "saved":
        tags_raw = filters.get("tags")
        tag_raw = filters.get("tag")
        exclude_tags_raw = filters.get("exclude_tags")
        if isinstance(tags_raw, Sequence) and not isinstance(tags_raw, (str, bytes)):
            included_tags = normalize_personal_tags(list(tags_raw))
        elif isinstance(tag_raw, str) and normalize_single_personal_tag(tag_raw):
            included_tags = normalize_personal_tags([tag_raw])
        included_keys = {tag.casefold() for tag in included_tags}
        if isinstance(exclude_tags_raw, Sequence) and not isinstance(
            exclude_tags_raw, (str, bytes)
        ):
            excluded_tags = [
                tag
                for tag in normalize_personal_tags(list(exclude_tags_raw))
                if tag.casefold() not in included_keys
            ]

    kwargs: dict[str, Any] = {
        "status": "saved" if view == "saved" else "recommended",
        "limit": None if (included_tags or excluded_tags or post_sort) else limit,
        "offset": 0,
        "search": search_raw or None,
        "search_mode": "literal",
        "genre": included_genres[0] if included_genres else None,
        "genres": included_genres or None,
        "exclude_genres": exclude_genres or None,
        "source_id": source_id,
        "length": length_raw if length_raw and length_raw != "all" else None,
        "series_mode": series_mode_raw if series_mode_raw and series_mode_raw != "all" else None,
        "author_familiarity": (
            author_familiarity_raw
            if author_familiarity_raw and author_familiarity_raw != "all"
            else None
        ),
        "published_after": published_after,
        "published_before": published_before,
        "release_status": (
            release_status_raw if release_status_raw and release_status_raw != "all" else None
        ),
        "award": award_raw if award_raw and award_raw.lower() != "all" else None,
        "honor_level": (
            honor_level_raw if honor_level_raw and honor_level_raw != "all" else None
        ),
        "owned_only": owned_only,
        "book_format": book_format_raw or None,
        "sort": query_sort,
        "include_imported": view == "saved",
        "track": False,
        "track_impressions": False,
    }
    if challenge_raw and challenge_raw != "all":
        kwargs["challenge"] = challenge_raw
    return kwargs, included_tags, excluded_tags
