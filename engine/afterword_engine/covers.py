"""Cover metadata lookup and safe URL fallbacks.

Book-list pages are inconsistent about exposing cover art.  A source can have
valid JSON-LD but no image, or it can point at an Open Library ISBN URL that
returns the service's 1x1 "not found" GIF.  This module keeps cover discovery
independent from the source parser and only talks to fixed, public metadata
providers.  It deliberately does not download arbitrary source-provided URLs
on the server, which keeps the cover enrichment path out of SSRF territory.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
import hashlib
import ipaddress
import json
import math
import re
import weakref
from datetime import UTC, date, datetime
from urllib.parse import urlencode, urlparse, urlsplit, urlunsplit

import httpx
from bs4 import BeautifulSoup

from . import google_books_access
from .call_numbers import (
    extract_openlibrary_ddc,
    extract_openlibrary_lcc,
    normalize_ddc,
    normalize_lcc,
)
from .catalog_guards import (
    catalog_derivative_subjects_conflict,
    catalog_language_allowed,
    catalog_language_codes,
    catalog_title_allowed,
)
from .catalog_ratings import matched_ratings
from .config import settings
from .http_bounds import JSON_CONTENT_TYPES, ResponseBoundsError, stream_response_async
from .identity import (
    _title_without_format_suffix,
    book_identity,
    book_openlibrary_work_id,
    clean_author_query,
    folded_author_cache_key,
    folded_author_matches,
    folded_catalog_title_identity_key,
    folded_title_matches,
)
from .isbn import canonical_isbn, isbn_parts
from .security import safe_error_message
from .subjects import (
    extract_classification_subjects,
    extract_series_subjects,
    normalize_subjects,
)

OPEN_LIBRARY_SEARCH = "https://openlibrary.org/search.json"
GOOGLE_BOOKS_SEARCH = "https://www.googleapis.com/books/v1/volumes"
PLACEHOLDER_COVER = "https://placehold.co/640x960"
OPEN_LIBRARY_WEB = "https://openlibrary.org"
ALLOWED_GOOGLE_BOOKS_PREVIEW_HOSTS = frozenset({"books.google.com"})
ALLOWED_PREVIEW_URL_HOSTS = frozenset({"openlibrary.org", "archive.org", "books.google.com"})


def _validate_allowed_preview_url(value: object, allowed_hosts: frozenset[str]) -> str:
    """Validate a preview URL against an allowlist and normalize it to HTTPS.

    Rejects non-HTTP(S) schemes, embedded credentials, non-default ports,
    control characters or whitespace, overly long URLs, and hosts outside
    ``allowed_hosts``.
    """

    if not isinstance(value, str):
        return ""
    raw = value.strip()
    if not raw or len(raw) > 2048:
        return ""
    if any(ord(ch) < 32 or ord(ch) == 127 or ch.isspace() for ch in raw):
        return ""
    try:
        parsed = urlsplit(raw)
    except ValueError:
        return ""
    default_port = {"http": 80, "https": 443}.get(parsed.scheme.casefold())
    if default_port is None:
        return ""
    if parsed.username is not None or parsed.password is not None:
        return ""
    try:
        port = parsed.port
    except ValueError:
        return ""
    if port is not None and port != default_port:
        return ""
    host = (parsed.hostname or "").casefold().rstrip(".").removeprefix("www.")
    if host not in allowed_hosts:
        return ""
    path = parsed.path or "/"
    if not path.startswith("/"):
        return ""
    return urlunsplit(("https", host, path, parsed.query, parsed.fragment))


def validate_google_books_preview_url(value: object) -> str:
    """Validate a Google Books ``previewLink`` and normalize it to HTTPS."""

    return _validate_allowed_preview_url(value, ALLOWED_GOOGLE_BOOKS_PREVIEW_HOSTS)


def google_books_preview_url(item: dict) -> str:
    """Return a volume's preview link only when Google says pages can be viewed."""

    access = item.get("accessInfo")
    if not isinstance(access, dict) or access.get("viewability") not in ("PARTIAL", "ALL_PAGES"):
        return ""
    return validate_google_books_preview_url((item.get("volumeInfo") or {}).get("previewLink"))


def validate_preview_url(value: object) -> str:
    """Validate a stored or rendered preview URL against the strict HTTPS allowlist."""

    return _validate_allowed_preview_url(value, ALLOWED_PREVIEW_URL_HOSTS)

# These hosts are common book-cover CDNs.  A source-host image is also allowed
# by ``safe_cover_url`` so publisher pages can keep their own artwork.
KNOWN_COVER_HOSTS = frozenset(
    {
        "covers.openlibrary.org",
        "images.openlibrary.org",
        "books.google.com",
        "books.googleusercontent.com",
        "googleusercontent.com",
        "images-na.ssl-images-amazon.com",
        "images.amazon.com",
        "static01.nyt.com",
        "penguinrandomhouse.com",
        "mzstatic.com",
        "gr-assets.com",
        "placehold.co",
    }
)
_KNOWN_COVER_HOST_SUFFIXES = tuple(f".{suffix}" for suffix in KNOWN_COVER_HOSTS)
_HTTPX_URL_TYPE = httpx.URL

METADATA_USER_AGENT = "Bookward/0.1 (+self-hosted book recommender)"
METADATA_NORMALIZATION_VERSION = "catalog-metadata-v1"
METADATA_GENRE_LIMIT = 12
METADATA_SETTING_PLACE_LIMIT = 8
METADATA_SETTING_PERIOD_LIMIT = 8
METADATA_SETTING_MAX_LENGTH = 80
SOURCE_PAYLOAD_LIMIT_BYTES = 8192
OPEN_LIBRARY_MIN_REQUEST_INTERVAL_SECONDS = 1.0
_CATALOG_PROVIDER_FAILURE_STATUSES = frozenset({
    "rate_limited",
    "credential_error",
    "server_error",
    "timeout",
    "http_error",
    "request_error",
    "invalid_json",
    "invalid_response",
})
_OPEN_LIBRARY_RATE_LIMITERS = weakref.WeakKeyDictionary()


def _classify_catalog_http_error(response: httpx.Response) -> str:
    status_code = response.status_code
    if status_code == 429:
        return "rate_limited"
    if status_code == 403:
        try:
            payload = response.json()
        except ValueError:
            payload = None
        if isinstance(payload, dict) and isinstance(payload.get("error"), dict):
            error_obj = payload["error"]
            reasons = " ".join(
                str(entry.get("reason") or "")
                for entry in (error_obj.get("errors") or [])
                if isinstance(entry, dict)
            )
            combined = f"{reasons} {error_obj.get('message') or ''}".casefold()
            if "rate" in combined or "quota" in combined:
                return "rate_limited"
        return "credential_error"
    if status_code in {400, 401}:
        return "credential_error"
    if status_code == 408:
        return "timeout"
    if status_code >= 500:
        return "server_error"
    return "http_error"


def _utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


async def _openlibrary_rate_sleep(delay: float) -> None:
    await asyncio.sleep(delay)


def _openlibrary_rate_clock(loop: asyncio.AbstractEventLoop) -> float:
    return loop.time()


async def wait_for_openlibrary_request_slot() -> None:
    """Reserve the shared one-request-per-second slot for Open Library."""
    loop = asyncio.get_running_loop()
    state = _OPEN_LIBRARY_RATE_LIMITERS.get(loop)
    if state is None:
        state = {"lock": asyncio.Lock(), "last_started": None}
        _OPEN_LIBRARY_RATE_LIMITERS[loop] = state
    async with state["lock"]:
        now = _openlibrary_rate_clock(loop)
        previous = state["last_started"]
        if previous is not None:
            delay = OPEN_LIBRARY_MIN_REQUEST_INTERVAL_SECONDS - (now - previous)
            if delay > 0:
                await _openlibrary_rate_sleep(delay)
        state["last_started"] = _openlibrary_rate_clock(loop)


async def _openlibrary_request(
    client: httpx.AsyncClient,
    url: str,
    **kwargs,
) -> httpx.Response:
    """Send a request through the shared Open Library rate budget."""

    await wait_for_openlibrary_request_slot()
    return await stream_response_async(
        client,
        "GET",
        url,
        max_bytes=settings.source_max_bytes,
        allowed_content_types=JSON_CONTENT_TYPES,
        allow_missing_content_type=True,
        raise_for_status=False,
        content_type_error="Open Library returned an unsupported content type",
        size_error="Open Library response is too large",
        **kwargs,
    )


def _bounded_source_payload(value: object) -> dict[str, object]:
    """Return a compact JSON-safe projection of a public provider record."""

    if not isinstance(value, dict):
        return {}
    node_budget = [128]

    def sanitize(item: object, depth: int = 0) -> object:
        if node_budget[0] <= 0:
            return "[omitted]"
        node_budget[0] -= 1
        if depth >= 5:
            return "[depth limited]"
        if isinstance(item, dict):
            return {
                str(key)[:48]: sanitize(child, depth + 1)
                for key, child in list(item.items())[:12]
            }
        if isinstance(item, (list, tuple)):
            return [sanitize(child, depth + 1) for child in list(item)[:12]]
        if isinstance(item, set):
            return [sanitize(child, depth + 1) for child in sorted(item, key=str)[:12]]
        if isinstance(item, str):
            return item[:12000]
        if item is None or isinstance(item, (bool, int, float)):
            return item
        return str(item)[:512]

    payload = sanitize(value)
    if not isinstance(payload, dict):
        return {}

    def encode() -> str:
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str)

    changed = payload != value
    while len(encode().encode("utf-8")) > SOURCE_PAYLOAD_LIMIT_BYTES - 32:
        string_values: list[tuple[object, object, str]] = []

        def collect(node: object) -> None:
            if isinstance(node, dict):
                for key, child in node.items():
                    if isinstance(child, str):
                        string_values.append((node, key, child))
                    else:
                        collect(child)
            elif isinstance(node, list):
                for index, child in enumerate(node):
                    if isinstance(child, str):
                        string_values.append((node, index, child))
                    else:
                        collect(child)

        collect(payload)
        if not string_values:
            encoded = encode()
            preview = encoded[: SOURCE_PAYLOAD_LIMIT_BYTES // 16]
            return {"truncated": True, "preview": preview}
        container, key, longest = max(string_values, key=lambda item: len(item[2].encode("utf-8")))
        next_length = max(0, len(longest) // 2)
        container[key] = longest[:next_length]
        changed = True
    if changed:
        payload["_truncated"] = True
    # Reserve space for the marker above; retain this final guard against
    # unusual dictionary shapes or escaping expansion.
    encoded = encode()
    if len(encoded.encode("utf-8")) > SOURCE_PAYLOAD_LIMIT_BYTES:
        return {"truncated": True, "preview": encoded[: SOURCE_PAYLOAD_LIMIT_BYTES // 16]}
    return payload


def _field_provenance(
    provider: str,
    provider_id: str,
    value: object,
    *,
    kind: str = "",
    source_field: str = "",
) -> dict[str, str]:
    normalized = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")) if isinstance(value, (list, dict)) else str(value or "")
    return {
        "provider": provider,
        "provider_id": provider_id,
        "kind": kind,
        "source_field": source_field,
        "value_sha256": hashlib.sha256(normalized.encode("utf-8")).hexdigest(),
        "normalization_version": METADATA_NORMALIZATION_VERSION,
    }


def metadata_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=min(settings.source_timeout_seconds, 6.0),
        follow_redirects=False,
        trust_env=False,
        headers={"User-Agent": METADATA_USER_AGENT},
    )


def _parse_cover_url(value: object) -> httpx.URL | None:
    if isinstance(value, _HTTPX_URL_TYPE):
        return value
    if not value:
        return None
    try:
        return httpx.URL(str(value))
    except Exception:
        return None


def _is_weak_parsed_cover_url(parsed: httpx.URL | None) -> bool:
    if parsed is None:
        return False
    host = (parsed.host or "").casefold().rstrip(".")
    return (
        host == "covers.openlibrary.org"
        and parsed.path.casefold().startswith("/b/isbn/")
    ) or host == "placehold.co"


def is_weak_cover_url(value: object) -> bool:
    """Identify known placeholder cover URLs that should be retried."""

    return _is_weak_parsed_cover_url(_parse_cover_url(value))


def _comparable_cover_host(host: str) -> str:
    normalized = (host or "").casefold().rstrip(".")
    if not normalized:
        return ""
    if normalized.startswith("www."):
        bare = normalized[4:]
        if "." in bare and not bare.startswith("."):
            try:
                ipaddress.ip_address(bare)
            except ValueError:
                return bare
    return normalized


def _iter_allowed_cover_source_urls(
    source_url: str | Iterable[str] = "",
    feed_url: str | Iterable[str] = "",
):
    if isinstance(source_url, str) and isinstance(feed_url, str):
        if source_url:
            yield source_url
        if feed_url and feed_url != source_url:
            yield feed_url
        return
    seen: set[str] = set()
    for group in (source_url, feed_url):
        if isinstance(group, str):
            if group and group not in seen:
                seen.add(group)
                yield group
        elif isinstance(group, Iterable):
            for candidate in group:
                if isinstance(candidate, str) and candidate and candidate not in seen:
                    seen.add(candidate)
                    yield candidate


def _safe_parsed_cover_url(
    parsed: httpx.URL | None,
    source_url: str | Iterable[str] = "",
    feed_url: str | Iterable[str] = "",
) -> str:
    if (
        parsed is None
        or parsed.scheme != "https"
        or not parsed.host
        or parsed.username
        or parsed.password
    ):
        return ""
    host = parsed.host.casefold().rstrip(".")
    domain, _, suffix = host.rpartition(".")
    if not domain or not suffix or suffix.isdecimal() or suffix in {"local", "localhost"}:
        return ""
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        return ""
    known = host in KNOWN_COVER_HOSTS or host.endswith(_KNOWN_COVER_HOST_SUFFIXES)
    if not known:
        cover_host = _comparable_cover_host(host)
        matched = False
        for candidate_source_url in _iter_allowed_cover_source_urls(source_url, feed_url):
            source = _parse_cover_url(candidate_source_url)
            if (
                source is None
                or source.scheme != "https"
                or not source.host
                or source.username
                or source.password
            ):
                continue
            source_host = _comparable_cover_host(source.host)
            if source_host and cover_host == source_host:
                matched = True
                break
        if not matched:
            return ""
    # Fragments are never sent to the image server and can carry misleading
    # state; remove them before serializing the URL returned to the browser.
    serialized = str(parsed)
    return str(parsed.copy_with(fragment=None)) if "#" in serialized else serialized


def safe_cover_url(
    value: object,
    source_url: str | Iterable[str] = "",
    feed_url: str | Iterable[str] = "",
) -> str:
    """Return a browser-safe HTTPS cover URL or an empty string.

    Image URLs are not fetched by the engine, but they are still untrusted
    content rendered by the web app.  HTTPS, no credentials, and either a
    known cover CDN or the source's own public host are required.  Query
    parameters are allowed because Google Books uses them for image variants.
    """

    return _safe_parsed_cover_url(_parse_cover_url(value), source_url, feed_url)


MAX_USER_COVER_URL_LENGTH = 1000


def validate_user_cover_url(value: object) -> str | None:
    """Validate a user-supplied custom cover URL.

    Returns ``None`` when ``value`` is ``None`` or blank (meaning reset to
    automatic cover selection).  Non-empty values must be public HTTPS URLs
    without embedded credentials, localhost/internal targets, or raw IP
    addresses.  The engine never fetches these URLs server-side.
    """
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("cover_url must be a valid HTTPS URL or null.")
    cleaned = value.strip()
    if not cleaned:
        return None
    if len(cleaned) > MAX_USER_COVER_URL_LENGTH:
        raise ValueError(
            f"cover_url must be {MAX_USER_COVER_URL_LENGTH:,} characters or fewer."
        )
    if any(ch.isspace() or ord(ch) < 32 for ch in cleaned):
        raise ValueError("cover_url must be a valid HTTPS URL without whitespace or control characters.")
    parsed = _parse_cover_url(cleaned)
    if parsed is None:
        raise ValueError("cover_url must be a valid HTTPS URL.")
    if parsed.scheme.casefold() != "https":
        raise ValueError("cover_url must use https://.")
    if (
        parsed.username
        or parsed.password
        or b"@" in parsed.netloc
        or "@" in (urlparse(cleaned).netloc or "")
    ):
        raise ValueError("cover_url must not include embedded credentials.")
    if not parsed.host:
        raise ValueError("cover_url must include a public hostname.")
    host = parsed.host.casefold().rstrip(".")
    bare_host = host.strip("[]")
    if (
        not bare_host
        or bare_host == "localhost"
        or bare_host.endswith(".localhost")
    ):
        raise ValueError("cover_url must not target localhost.")
    try:
        ipaddress.ip_address(bare_host)
    except ValueError:
        pass
    else:
        raise ValueError("cover_url must use a domain name rather than a raw IP address.")
    domain, _, suffix = bare_host.rpartition(".")
    if (
        not domain
        or not suffix
        or suffix.isdecimal()
        or suffix in {"local", "localhost", "internal"}
    ):
        raise ValueError("cover_url must use a public domain name.")
    if all(
        part.isdecimal() or part.startswith(("0x", "0X"))
        for part in bare_host.split(".")
        if part
    ):
        raise ValueError("cover_url must use a domain name rather than a raw IP address.")
    serialized = str(parsed)
    return str(parsed.copy_with(fragment=None)) if "#" in serialized else serialized


def user_safe_cover_url(value: object) -> str:
    """Return a validated user-supplied HTTPS cover URL or an empty string."""
    try:
        return validate_user_cover_url(value) or ""
    except ValueError:
        return ""


def _usable_cover_url(
    supplied: object,
    source_url: str | Iterable[str] = "",
    feed_url: str | Iterable[str] = "",
) -> str:
    parsed = _parse_cover_url(supplied)
    if parsed is None or _is_weak_parsed_cover_url(parsed):
        return ""
    return _safe_parsed_cover_url(parsed, source_url, feed_url)


def placeholder_cover_url(title: str, author: str) -> str:
    """Build a stable image URL for books with no provider artwork.

    This is intentionally a real image endpoint rather than a blank value, so
    cards retain their visual rhythm while a provider is unavailable.  The
    title and author are encoded as text by the placeholder service and never
    interpreted as markup or a URL by Bookward.
    """

    text = f"{title}\n{author}".strip()[:180]
    return f"{PLACEHOLDER_COVER}/0f172a/f8fafc/png?{urlencode({'text': text})}"


def cover_url_from_open_library(cover_id: object) -> str:
    try:
        identifier = int(cover_id)
    except (TypeError, ValueError):
        return ""
    if identifier <= 0:
        return ""
    return f"https://covers.openlibrary.org/b/id/{identifier}-L.jpg"


def canonical_book_source_url(
    title: str,
    author: str,
    source_url: object = "",
    item: object = None,
) -> str:
    """Return a durable public book link for recommendation cards.

    Open Library's ISBN route is only resolvable when that exact ISBN exists in
    its catalog. Upcoming-book feeds frequently publish provisional ISBNs, so
    those links become dead 404s even though the title is searchable. Reader
    list pages identify a recommendation source but not the individual book;
    promote them to a verified Open Library work page when available, or fall
    back to the public search route.
    """

    value = str(source_url or "").strip()
    if not value:
        return ""
    try:
        parsed = urlparse(value)
    except ValueError:
        parsed = None
    is_openlibrary = (
        parsed
        and parsed.scheme in {"http", "https"}
        and (parsed.hostname or "").casefold().rstrip(".")
        in {"openlibrary.org", "www.openlibrary.org"}
    )
    path = parsed.path.casefold() if parsed else ""
    is_list_page = path.startswith("/people/") and "/lists/" in path
    if is_openlibrary and is_list_page and item is not None:
        work_url = book_openlibrary_work_id(item)
        if work_url:
            return f"{OPEN_LIBRARY_WEB}{work_url}"
    if is_openlibrary and (path.startswith("/isbn/") or is_list_page):
        params = urlencode({"title": title[:300], "author": author[:200]})
        return f"{OPEN_LIBRARY_WEB}/search?{params}"
    return value


def _google_cover_url(image_links: object) -> str:
    if not isinstance(image_links, dict):
        return ""
    # Prefer the largest variant while accepting the shape returned by older
    # Google Books records.
    for key in ("extraLarge", "large", "medium", "thumbnail", "smallThumbnail"):
        value = image_links.get(key)
        if value:
            return safe_cover_url(str(value).replace("http://", "https://"))
    return ""


def _normalized_title(value: object) -> str:
    return folded_catalog_title_identity_key(value)


def _title_matches(wanted: str, candidate: object) -> bool:
    """Require a folded title match before using catalog metadata."""

    return folded_title_matches(wanted, candidate)


def _author_matches(wanted: str, candidates: object) -> bool:
    """Match a folded author name or its first initial and surname.

    Catalogs vary in whether they include middle names, initials, Latin
    diacritics, or contributor role tags. A shared surname alone is too weak to
    attach descriptions or subjects to a work.
    """

    if isinstance(candidates, str):
        candidates = [candidates]
    if not isinstance(candidates, (list, tuple)):
        return False
    return folded_author_matches(wanted, candidates)


def _catalog_genres(value: object, limit: int = 8) -> list[str]:
    values = normalize_subjects(value, limit=limit)
    return [_clean_metadata_text(genre, 80) for genre in values]


def normalize_setting_facets(
    value: object,
    *,
    limit: int = METADATA_SETTING_PLACE_LIMIT,
) -> list[str]:
    """Normalize, trim, deduplicate, and cap Open Library setting place/time facets."""

    if value is None or isinstance(value, bool):
        return []
    raw_items: list[object]
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return []
        if stripped.startswith("["):
            try:
                parsed = json.loads(stripped)
            except (TypeError, ValueError, json.JSONDecodeError):
                return []
            if not isinstance(parsed, list):
                return []
            raw_items = parsed
        else:
            raw_items = [stripped]
    elif isinstance(value, (list, tuple)):
        raw_items = list(value)
    else:
        return []

    max_items = max(0, int(limit))
    if max_items == 0:
        return []
    facets: list[str] = []
    seen: set[str] = set()
    for item in raw_items:
        if item is None or isinstance(item, bool):
            continue
        cleaned = _clean_metadata_text(item, METADATA_SETTING_MAX_LENGTH)
        if not cleaned:
            continue
        key = cleaned.casefold()
        if key in seen:
            continue
        seen.add(key)
        facets.append(cleaned)
        if len(facets) >= max_items:
            break
    return facets


_UNKNOWN_COVER_AUTHOR_RE = re.compile(
    r"^(?:unknown(?:\s+author)?|n/?a|none|null|various(?:\s+authors?)?|anonymous|staff)$",
    re.IGNORECASE,
)


def _is_unknown_cover_author(value: object) -> bool:
    cleaned = _clean_metadata_text(value, 300)
    return len(cleaned) < 2 or bool(_UNKNOWN_COVER_AUTHOR_RE.fullmatch(cleaned))


def _author_display(value: object) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, (list, tuple)):
        return ", ".join(str(author) for author in value if author)
    return ""


def _clean_metadata_text(value: object, limit: int = 4000) -> str:
    if isinstance(value, dict):
        value = value.get("value") or value.get("text") or ""
    if isinstance(value, list):
        value = " ".join(
            str(item.get("value") or item.get("text") or "")
            if isinstance(item, dict)
            else str(item)
            for item in value
        )
    text = BeautifulSoup(str(value or ""), "html.parser").get_text(" ", strip=True)
    return re.sub(r"\s+", " ", text).strip()[:limit]


def _publication_date(value: object) -> tuple[str, str] | tuple[None, None]:
    raw = str(value or "").strip()
    if not raw:
        return None, None
    if match := re.match(r"^(\d{4})-(\d{2})-(\d{2})", raw):
        try:
            date.fromisoformat(match.group(0))
        except ValueError:
            return None, None
        return match.group(0), "day"
    if match := re.fullmatch(r"(\d{4})-(\d{2})", raw):
        try:
            date.fromisoformat(f"{match.group(1)}-{match.group(2)}-01")
        except ValueError:
            return None, None
        return f"{match.group(1)}-{match.group(2)}-01", "month"
    if match := re.fullmatch(r"(\d{4})", raw):
        return f"{match.group(1)}-01-01", "year"
    for fmt in ("%B %d, %Y", "%b %d, %Y"):
        try:
            parsed = datetime.strptime(raw, fmt)
        except ValueError:
            continue
        return parsed.date().isoformat(), "day"
    return None, None


_MIN_WORK_PUBLICATION_YEAR = 1000


def _max_work_publication_year(today: date | None = None) -> int:
    current_year = (today or datetime.now(UTC).date()).year
    return current_year + 1


def _openlibrary_publication_date(
    record: object,
    *,
    today: date | None = None,
) -> tuple[str | None, str | None, str]:
    """Return a bounded Open Library work publication date and its source field.

    Open Library ``first_publish_date`` and ``first_publish_year`` describe the
    work's original publication rather than a modern edition reissue. Year-only
    work dates normalize to ``YYYY-01-01`` with ``date_kind="year"`` (and
    month-only dates to ``YYYY-MM-01`` with ``date_kind="month"``). Years
    outside ``[1000, current_utc_year + 1]`` are rejected so polluted future
    work years cannot outrank valid edition dates.
    """

    if not isinstance(record, dict):
        return None, None, ""
    max_year = _max_work_publication_year(today)
    for source_field in ("first_publish_date", "first_publish_year"):
        raw_value = record.get(source_field)
        if not raw_value or isinstance(raw_value, bool):
            continue
        release_date, date_kind = _publication_date(raw_value)
        if not release_date or not date_kind:
            continue
        year = int(release_date[:4])
        if _MIN_WORK_PUBLICATION_YEAR <= year <= max_year:
            return release_date, date_kind, source_field
    return None, None, ""


MAX_PAGE_COUNT = (1 << 63) - 1
_PAGE_COUNT_STR_RE = re.compile(r"\A[0-9]+(?:\.0+)?\Z")
_MAX_PAGE_COUNT_DIGITS = len(str(MAX_PAGE_COUNT))


def parse_page_count(value: object) -> int | None:
    """Return a positive SQLite-safe integer page count, or None when missing or invalid."""

    if value is None or isinstance(value, bool):
        return None
    parsed: int | None = None
    if isinstance(value, int):
        parsed = value
    elif isinstance(value, float):
        if math.isfinite(value) and value.is_integer():
            parsed = int(value)
    elif isinstance(value, str):
        cleaned = value.strip()
        if _PAGE_COUNT_STR_RE.fullmatch(cleaned):
            digits = cleaned.split(".", 1)[0].lstrip("0")
            if digits and len(digits) <= _MAX_PAGE_COUNT_DIGITS:
                parsed = int(digits)
    if parsed is None or parsed <= 0 or parsed > MAX_PAGE_COUNT:
        return None
    return parsed


async def _lookup_open_library_record(
    title: str,
    author: str,
    client: httpx.AsyncClient | None = None,
    *,
    isbn: str = "",
    include_ratings: bool = False,
) -> dict[str, object]:
    query_title = _title_without_format_suffix(title) or title
    query_author = clean_author_query(author)
    trace: dict[str, object] = {
        "provider": "openlibrary",
        "fetched_at": _utc_now(),
        "query_kind": "isbn" if isbn else "title_author",
        "status": "request_error",
    }
    if not isbn and (not _normalized_title(title) or _is_unknown_cover_author(query_author)):
        trace["status"] = "skipped"
        return {"_fetch_trace": trace}
    params = {
        ("isbn" if isbn else "title"): isbn or query_title[:500],
        **({} if isbn else {"author": query_author[:300]}),
        "limit": 5,
        "fields": "key,title,author_name,cover_i,first_publish_year,first_publish_date,first_sentence,description,subject,place,time,isbn,isbn13,language,number_of_pages_median,ddc,lcc"
        + (",ratings_average,ratings_count" if include_ratings and settings.community_ratings_enabled else ""),
    }
    try:
        if client is None:
            async with metadata_client() as owned_client:
                response = await _openlibrary_request(owned_client, OPEN_LIBRARY_SEARCH, params=params)
        else:
            response = await _openlibrary_request(client, OPEN_LIBRARY_SEARCH, params=params)
        trace["http_status"] = response.status_code
        if response.is_error:
            trace["status"] = _classify_catalog_http_error(response)
            return {"_fetch_trace": trace}
        try:
            payload = response.json()
        except ValueError:
            trace["status"] = "invalid_json"
            return {"_fetch_trace": trace}
    except Exception as exc:
        trace["error_type"] = type(exc).__name__
        return {"_fetch_trace": trace}
    docs = payload.get("docs", []) if isinstance(payload, dict) else []
    if not isinstance(docs, list):
        trace["status"] = "invalid_response"
        return {"_fetch_trace": trace}
    wanted = _normalized_title(title)
    matched: list[dict[str, object]] = []
    mismatched_identifiers = 0
    rejected_language_count = 0
    rejected_title_guard_count = 0
    rejected_derivative_subject_count = 0
    for doc in docs:
        if not isinstance(doc, dict):
            continue
        returned_isbns = [doc.get("isbn13"), doc.get("isbn")]
        evidence, identifier_verified = (
            _isbn_identifier_evidence(isbn, returned_isbns)
            if isbn
            else ("not_applicable", False)
        )
        if isbn and evidence == "mismatch":
            mismatched_identifiers += 1
            continue
        if not catalog_title_allowed(title, doc.get("title")):
            rejected_title_guard_count += 1
            continue
        catalog_title = _clean_metadata_text(doc.get("title"), 500)
        title_ok = (
            bool(isbn and identifier_verified and catalog_title)
            if not wanted
            else _title_matches(title, doc.get("title"))
        )
        authors = doc.get("author_name")
        catalog_author = _author_display(authors)
        author_ok = (
            bool(isbn and not _is_unknown_cover_author(catalog_author))
            if _is_unknown_cover_author(author)
            else _author_matches(author, authors)
        )
        if not title_ok or not author_ok:
            continue
        if not catalog_language_allowed(title, doc.get("language")):
            rejected_language_count += 1
            continue
        if catalog_derivative_subjects_conflict(title, doc.get("subject")):
            rejected_derivative_subject_count += 1
            continue
        release_date, date_kind, release_date_source_field = _openlibrary_publication_date(doc)
        synopsis = _clean_metadata_text(doc.get("description"))
        opening_sentence = _clean_metadata_text(doc.get("first_sentence"), 1500)
        description = synopsis or opening_sentence
        description_kind = "synopsis" if synopsis else "opening_sentence" if opening_sentence else ""
        provider_id = str(doc.get("key") or "")
        genres = _catalog_genres(doc.get("subject"), limit=METADATA_GENRE_LIMIT)
        setting_places = normalize_setting_facets(
            doc.get("place"), limit=METADATA_SETTING_PLACE_LIMIT
        )
        setting_periods = normalize_setting_facets(
            doc.get("time"), limit=METADATA_SETTING_PERIOD_LIMIT
        )
        series_tags = extract_series_subjects(doc.get("subject"))
        subject_ddc, subject_lcc = extract_classification_subjects(doc.get("subject"))
        doc_ddc = extract_openlibrary_ddc(doc.get("ddc")) or normalize_ddc(subject_ddc)
        doc_lcc = extract_openlibrary_lcc(doc.get("lcc")) or normalize_lcc(subject_lcc)
        identifiers = _isbn_provenance_values(isbn, returned_isbns)
        doc_languages = sorted(catalog_language_codes(doc.get("language")))
        page_count = parse_page_count(doc.get("number_of_pages_median"))
        raw_payload: dict[str, object] = {
            "key": provider_id,
            "title": _clean_metadata_text(doc.get("title"), 500),
            "authors": [_clean_metadata_text(value, 300) for value in (authors if isinstance(authors, list) else [authors]) if value],
            "description": synopsis,
            "opening_sentence": opening_sentence,
            "genres": genres,
            "identifiers": identifiers,
            "publication_date": _clean_metadata_text(doc.get(release_date_source_field), 40) if release_date else "",
            "publication_date_source_field": release_date_source_field if release_date else "",
            "cover_id": str(doc.get("cover_i") or "")[:40],
        }
        if setting_places:
            raw_payload["setting_places"] = setting_places
        if setting_periods:
            raw_payload["setting_periods"] = setting_periods
        if doc_languages:
            raw_payload["languages"] = doc_languages
        if series_tags:
            raw_payload["series_tags"] = series_tags
        if doc_ddc:
            raw_payload["ddc"] = doc_ddc
        if doc_lcc:
            raw_payload["lcc"] = doc_lcc
        if page_count is not None:
            raw_payload["page_count"] = page_count
        matched.append({
            "cover_url": cover_url_from_open_library(doc.get("cover_i")),
            "description": description,
            "description_kind": description_kind,
            "description_source_field": "description" if synopsis else "first_sentence" if opening_sentence else "",
            "opening_sentence": opening_sentence,
            "release_date": release_date or "",
            "date_kind": date_kind or "",
            "release_date_source_field": release_date_source_field if release_date else "",
            "genres": genres,
            "setting_places": setting_places,
            "setting_periods": setting_periods,
            "ddc": doc_ddc,
            "lcc": doc_lcc,
            "page_count": page_count,
            "_page_identifiers": identifiers,
            "provider": "openlibrary",
            "provider_id": provider_id,
            "catalog_title": str(doc.get("title") or ""),
            "catalog_author": _author_display(authors),
            **({"rating_average": doc.get("ratings_average"), "rating_count": doc.get("ratings_count")}
               if include_ratings and settings.community_ratings_enabled else {}),
            "title_match": 1.0,
            "author_match": 1.0,
            "_fetched_at": trace["fetched_at"],
            "_source_payload": _bounded_source_payload(raw_payload),
        })
    trace["matched_count"] = len(matched)
    trace["mismatched_identifier_count"] = mismatched_identifiers
    trace["rejected_language_count"] = rejected_language_count
    trace["rejected_title_guard_count"] = rejected_title_guard_count
    trace["rejected_derivative_subject_count"] = rejected_derivative_subject_count
    if not matched:
        trace["status"] = "no_match"
        if isbn:
            trace["identifier_evidence"] = "mismatch" if mismatched_identifiers else "no_result"
            trace["identifier_verified"] = False
        return {"_fetch_trace": trace}
    date_rank = {"day": 3, "month": 2, "year": 1}
    best = max(
        matched,
        key=lambda value: (
            value.get("description_kind") == "synopsis",
            len(str(value.get("description") or "")),
            date_rank.get(str(value.get("date_kind") or ""), 0),
            len(value.get("genres") or []),
            bool(value.get("cover_url")),
        ),
    )
    trace.update({
        "status": "matched",
        "provider_id": best.get("provider_id", ""),
        "available_fields": [
            field for field in ("description", "genres", "release_date", "cover_url")
            if best.get(field)
        ],
    })
    source_payload = best.get("_source_payload", {})
    returned_identifiers = source_payload.get("identifiers", []) if isinstance(source_payload, dict) else []
    evidence, verified = _isbn_identifier_evidence(isbn, returned_identifiers)
    trace["identifier_evidence"] = evidence
    trace["identifier_verified"] = verified
    if include_ratings and settings.community_ratings_enabled:
        best["_matched_ratings"] = matched_ratings(matched)
    best["_fetch_trace"] = trace
    return best


async def _lookup_google_books_record(
    title: str,
    author: str,
    client: httpx.AsyncClient | None = None,
    *,
    isbn: str = "",
    google_books_api_key: str = "",
    include_ratings: bool = False,
) -> dict[str, object]:
    query_title = _title_without_format_suffix(title) or title
    query_author = clean_author_query(author)
    trace: dict[str, object] = {
        "provider": "google_books",
        "fetched_at": _utc_now(),
        "query_kind": "isbn" if isbn else "title_author",
        "status": "request_error",
    }
    if not google_books_api_key:
        return {}
    if not isbn and (not _normalized_title(title) or _is_unknown_cover_author(query_author)):
        trace["status"] = "skipped"
        return {"_fetch_trace": trace}
    active_pause = google_books_access.pause_status(google_books_api_key)
    if active_pause:
        trace["status"] = active_pause
        return {"_fetch_trace": trace}
    params = {"q": f"isbn:{isbn}" if isbn else f"intitle:{query_title[:300]} inauthor:{query_author[:200]}", "maxResults": 5}
    # Google Books accepts credentials as a query parameter. The URL is
    # intentionally excluded from traces and logs so this stays private.
    params["key"] = google_books_api_key
    try:
        if client is None:
            async with metadata_client() as owned_client:
                response = await stream_response_async(
                    owned_client,
                    "GET",
                    GOOGLE_BOOKS_SEARCH,
                    params=params,
                    max_bytes=settings.source_max_bytes,
                    allowed_content_types=JSON_CONTENT_TYPES,
                    allow_missing_content_type=True,
                    raise_for_status=False,
                    content_type_error="Google Books returned an unsupported content type",
                    size_error="Google Books response is too large",
                )
        else:
            response = await stream_response_async(
                client,
                "GET",
                GOOGLE_BOOKS_SEARCH,
                params=params,
                max_bytes=settings.source_max_bytes,
                allowed_content_types=JSON_CONTENT_TYPES,
                allow_missing_content_type=True,
                raise_for_status=False,
                content_type_error="Google Books returned an unsupported content type",
                size_error="Google Books response is too large",
            )
        if google_books_access.note_quota_response(google_books_api_key, response):
            trace["status"] = (
                google_books_access.pause_status(google_books_api_key)
                or google_books_access.PAUSED_STATUS
            )
            return {"_fetch_trace": trace}
        trace["http_status"] = response.status_code
        if response.is_error:
            trace["status"] = _classify_catalog_http_error(response)
            return {"_fetch_trace": trace}
        try:
            payload = response.json()
        except ValueError:
            trace["status"] = "invalid_json"
            return {"_fetch_trace": trace}
    except Exception as exc:
        trace["error_type"] = type(exc).__name__
        return {"_fetch_trace": trace}
    items = payload.get("items", []) if isinstance(payload, dict) else []
    if not isinstance(items, list):
        trace["status"] = "invalid_response"
        return {"_fetch_trace": trace}
    wanted = _normalized_title(title)
    matched: list[dict[str, object]] = []
    mismatched_identifiers = 0
    rejected_language_count = 0
    rejected_title_guard_count = 0
    rejected_derivative_subject_count = 0
    for item in items:
        info = item.get("volumeInfo", {}) if isinstance(item, dict) else {}
        if not isinstance(info, dict):
            continue
        identifiers = [
            value.get("identifier")
            for value in info.get("industryIdentifiers", [])
            if isinstance(value, dict) and value.get("type") in {"ISBN_10", "ISBN_13"}
        ]
        evidence, identifier_verified = (
            _isbn_identifier_evidence(isbn, identifiers)
            if isbn
            else ("not_applicable", False)
        )
        if isbn and evidence == "mismatch":
            mismatched_identifiers += 1
            continue
        if not catalog_title_allowed(title, info.get("title")):
            rejected_title_guard_count += 1
            continue
        catalog_title = _clean_metadata_text(info.get("title"), 500)
        title_ok = (
            bool(isbn and identifier_verified and catalog_title)
            if not wanted
            else _title_matches(title, info.get("title"))
        )
        catalog_author = _author_display(info.get("authors"))
        author_ok = (
            bool(isbn and not _is_unknown_cover_author(catalog_author))
            if _is_unknown_cover_author(author)
            else _author_matches(author, info.get("authors"))
        )
        if not title_ok or not author_ok:
            continue
        if not catalog_language_allowed(title, info.get("language")):
            rejected_language_count += 1
            continue
        if catalog_derivative_subjects_conflict(title, info.get("categories")):
            rejected_derivative_subject_count += 1
            continue
        release_date, date_kind = _publication_date(info.get("publishedDate"))
        description = _clean_metadata_text(info.get("description"))
        genres = _catalog_genres(info.get("categories"), limit=METADATA_GENRE_LIMIT)
        provider_id = str(item.get("id") or "")
        info_languages = sorted(catalog_language_codes(info.get("language")))
        page_count = parse_page_count(info.get("pageCount"))
        preview_url = google_books_preview_url(item)
        raw_payload: dict[str, object] = {
            "id": provider_id,
            "title": _clean_metadata_text(info.get("title"), 500),
            "authors": [_clean_metadata_text(value, 300) for value in (info.get("authors") if isinstance(info.get("authors"), list) else [info.get("authors")]) if value],
            "description": description,
            "genres": genres,
            "identifiers": _isbn_provenance_values(isbn, identifiers),
            "publication_date": _clean_metadata_text(info.get("publishedDate"), 40),
            "publication_date_source_field": "publishedDate" if release_date else "",
            "cover_url": _google_cover_url(info.get("imageLinks")),
        }
        if info_languages:
            raw_payload["languages"] = info_languages
        if page_count is not None:
            raw_payload["page_count"] = page_count
        if preview_url:
            raw_payload["preview_url"] = preview_url
        matched.append({
            "cover_url": _google_cover_url(info.get("imageLinks")),
            "description": description,
            "description_kind": "synopsis" if description else "",
            "description_source_field": "description" if description else "",
            "preview_url": preview_url,
            "release_date": release_date or "",
            "date_kind": date_kind or "",
            "release_date_source_field": "publishedDate" if release_date else "",
            "genres": genres,
            "page_count": page_count,
            "_page_identifiers": identifiers,
            "provider": "google_books",
            "provider_id": provider_id,
            "catalog_title": str(info.get("title") or ""),
            "catalog_author": _author_display(info.get("authors")),
            **({"rating_average": info.get("averageRating"), "rating_count": info.get("ratingsCount")}
               if include_ratings and settings.community_ratings_enabled else {}),
            "title_match": 1.0,
            "author_match": 1.0,
            "_fetched_at": trace["fetched_at"],
            "_source_payload": _bounded_source_payload(raw_payload),
        })
    trace["matched_count"] = len(matched)
    trace["mismatched_identifier_count"] = mismatched_identifiers
    trace["rejected_language_count"] = rejected_language_count
    trace["rejected_title_guard_count"] = rejected_title_guard_count
    trace["rejected_derivative_subject_count"] = rejected_derivative_subject_count
    if not matched:
        trace["status"] = "no_match"
        if isbn:
            trace["identifier_evidence"] = "mismatch" if mismatched_identifiers else "no_result"
            trace["identifier_verified"] = False
        return {"_fetch_trace": trace}
    date_rank = {"day": 3, "month": 2, "year": 1}
    best = max(
        matched,
        key=lambda value: (
            value.get("description_kind") == "synopsis",
            len(str(value.get("description") or "")),
            date_rank.get(str(value.get("date_kind") or ""), 0),
            len(value.get("genres") or []),
            bool(value.get("cover_url")),
        ),
    )
    trace.update({
        "status": "matched",
        "provider_id": best.get("provider_id", ""),
        "available_fields": [
            field for field in ("description", "genres", "release_date", "cover_url")
            if best.get(field)
        ],
    })
    source_payload = best.get("_source_payload", {})
    returned_identifiers = source_payload.get("identifiers", []) if isinstance(source_payload, dict) else []
    evidence, verified = _isbn_identifier_evidence(isbn, returned_identifiers)
    trace["identifier_evidence"] = evidence
    trace["identifier_verified"] = verified
    if include_ratings and settings.community_ratings_enabled:
        best["_matched_ratings"] = matched_ratings(matched)
    # Synopsis selection can choose a different valid volume from the one that
    # has the requested ISBN. Retain page evidence from all accepted volumes
    # without changing which record supplies the other fields.
    best["_page_candidates"] = _page_candidates(matched)
    best["_fetch_trace"] = trace
    return best


def _isbn_display_values(values: object) -> list[str]:
    result: list[str] = []

    def collect(value: object) -> None:
        if isinstance(value, (list, tuple, set)):
            for item in value:
                collect(item)
            return
        raw = re.sub(r"[^0-9Xx]", "", str(value or ""))
        if len(raw) in {10, 13} and canonical_isbn(raw):
            normalized = raw.upper()
            if normalized not in result:
                result.append(normalized)

    collect(values)
    return result[:8]


def _matching_returned_isbn(query: object, returned: object) -> str:
    """Find an exact ISBN match anywhere in a provider's identifier list."""

    query13, query10 = isbn_parts(query)
    if not (query13 or query10):
        return ""

    def visit(value: object):
        if isinstance(value, (list, tuple, set)):
            for item in value:
                yield from visit(item)
            return
        raw = re.sub(r"[^0-9Xx]", "", str(value or ""))
        if len(raw) in {10, 13} and canonical_isbn(raw):
            yield raw.upper()

    for value in visit(returned):
        returned13, returned10 = isbn_parts(value)
        if (query13 and returned13 == query13) or (query10 and returned10 == query10):
            return value
    return ""


def _isbn_provenance_values(query: object, returned: object) -> list[str]:
    """Keep a bounded identifier projection with the query match promoted."""

    values = _isbn_display_values(returned)
    matching = _matching_returned_isbn(query, returned)
    if matching and matching not in values:
        values = [matching, *values[:7]]
    elif matching:
        values = [matching, *(value for value in values if value != matching)][:8]
    return values


def _query_isbn_matches(query: object, returned: object) -> bool:
    """Reject ISBN-query results whose returned valid ISBNs contradict it."""

    evidence, _ = _isbn_identifier_evidence(query, returned)
    return evidence != "mismatch"


def _isbn_identifier_evidence(query: object, returned: object) -> tuple[str, bool]:
    """Distinguish exact returned identifiers from providers that omit them."""

    query13, query10 = isbn_parts(query)
    if not (query13 or query10):
        return "not_applicable", False
    matched = _matching_returned_isbn(query, returned)
    if matched:
        return "matched", True
    returned_values = _isbn_display_values(returned)
    if not returned_values:
        # Some provider work records omit edition identifiers altogether.
        return "absent", False
    return "mismatch", False


def _page_candidates(records: Iterable[dict[str, object]]) -> list[tuple[int, str, str]]:
    """Keep only unambiguous edition counts from accepted Google volumes."""
    candidates = []
    for record in records:
        identifiers = record.get("_page_identifiers")
        pages = parse_page_count(record.get("page_count"))
        if pages is not None and isinstance(identifiers, list):
            editions = {canonical_isbn(value) for value in identifiers} - {""}
            if len(editions) == 1:
                candidates.append((pages, str(record.get("provider_id") or ""), editions.pop()))
    return candidates


def _catalog_page_count(
    records: list[dict[str, object]], isbn13: str,
) -> tuple[int | None, dict[str, str]]:
    """Prefer an unambiguous edition over a compatible work-level estimate."""
    edition_counts: dict[int, str] = {}
    estimate: tuple[int | None, dict[str, str]] = (None, {})
    for record in records:
        provider = str(record.get("provider") or "")
        google = provider == "google_books"
        # The volume with the best synopsis may not be the requested edition.
        # A volume that names different editions cannot verify either one.
        volumes = record.get("_page_candidates")
        if google and isbn13 and isinstance(volumes, list):
            for pages, volume_id, edition in volumes:
                if edition == isbn13:
                    edition_counts.setdefault(pages, volume_id)

        pages = parse_page_count(record.get("page_count"))
        if pages is None or estimate[0] is not None:
            continue
        evidence, _ = _isbn_identifier_evidence(isbn13, record.get("_page_identifiers"))
        # Multiple Google volumes can disagree on the count for a single
        # ISBN. Never break that tie with the chosen synopsis. Open Library
        # supplies a work median even when queried by ISBN.
        if evidence == "mismatch" or (google and isbn13):
            continue
        estimate = pages, _field_provenance(
            provider, str(record.get("provider_id") or ""), pages, kind="estimate",
            source_field="pageCount" if google else "number_of_pages_median",
        )
    if len(edition_counts) == 1:
        count, volume_id = edition_counts.popitem()
        return count, _field_provenance(
            "google_books", volume_id, count, kind="edition", source_field="pageCount",
        )
    return estimate


def _record_page_source(
    provenance: dict, count: int | None, source: dict[str, str],
) -> None:
    """Record the selected volume even when a different one supplies the synopsis."""
    if count is None or not source:
        return
    provenance["fields"]["page_count"] = source
    if source["kind"] != "edition":
        return
    for item in provenance["source_payloads"]:
        if item.get("provider") == source["provider"] and item.get("provider_id") == source["provider_id"]:
            return
    provenance["source_payloads"].append({
        "provider": source["provider"], "provider_id": source["provider_id"],
        "payload": {"page_count": count},
    })


async def resolve_book_metadata(
    title: str,
    author: str,
    supplied: object = "",
    source_url: str = "",
    description: object = "",
    release_date: object = "",
    genres: object = (),
    client: httpx.AsyncClient | None = None,
    lookup_cache: dict[tuple[str, ...], asyncio.Task[dict[str, object]]] | None = None,
    expected_provider: str = "",
    expected_provider_id: str = "",
    isbn13: object = "",
    isbn10: object = "",
    prefer_catalog_synopsis: bool = False,
    google_books_api_key: str = "",
    prefer_isbn_cover: bool = False,
    feed_url: str | Iterable[str] = "",
    rating_provider: str = "",
    rating_provider_id: str = "",
    include_catalog_ratings: bool = False,
) -> dict[str, object]:
    """Resolve summary, publication date, and cover from public book catalogs.

    Source pages frequently expose covers but omit descriptions or dates.  This
    enrichment is best-effort and only uses fixed public providers; callers can
    safely persist the returned fields without making recommendation rendering
    depend on a remote catalog being available. When ``prefer_isbn_cover`` is
    set, a catalog cover replaces source artwork only after the provider returns
    the same ISBN and the title and author also match.
    """

    supplied_url = _usable_cover_url(supplied, source_url, feed_url)
    source_isbn13, source_isbn10 = isbn_parts(isbn13, isbn10)
    source_genres = _catalog_genres(genres, limit=METADATA_GENRE_LIMIT)
    result: dict[str, object] = {
        "cover_url": supplied_url,
        "description": _clean_metadata_text(description),
        "release_date": str(release_date or ""),
        "release_date_source_field": "",
        "date_kind": "",
        "genres": [],
        "setting_places": [],
        "setting_periods": [],
        "page_count": None,
        "provider": "",
        "provider_id": "",
        "work_id": "",
        "catalog_title": "",
        "catalog_author": "",
        "resolved_title": "",
        "resolved_author": "",
        "title_match": 0.0,
        "author_match": 0.0,
        "description_provider": "",
        "description_provider_id": "",
        "description_kind": "",
        "description_candidate": {},
        "opening_sentence": "",
        "opening_sentence_provider": "",
        "opening_sentence_provider_id": "",
        "preview_url": "",
        "preview_url_provider": "",
        "preview_url_provider_id": "",
        "genres_provider": "",
        "genres_provider_id": "",
        "setting_places_provider": "",
        "setting_places_provider_id": "",
        "setting_periods_provider": "",
        "setting_periods_provider_id": "",
        "cover_provider": "",
        "cover_provider_id": "",
        "release_date_provider": "",
        "release_date_provider_id": "",
    }
    needs_description = not result["description"]
    needs_release_date = not result["release_date"]
    needs_genres = len(source_genres) < METADATA_GENRE_LIMIT
    traces: list[dict[str, object]] = []
    records: list[dict[str, object]] = []
    has_source_isbn = bool(source_isbn13 or source_isbn10)
    title_is_blank = not _clean_metadata_text(title, 500)
    author_is_unknown = _is_unknown_cover_author(author)
    if (
        (
            needs_description
            or needs_release_date
            or needs_genres
            or not supplied_url
            or (prefer_isbn_cover and has_source_isbn)
            or (author_is_unknown and has_source_isbn)
            or (title_is_blank and has_source_isbn)
        )
        and (not title_is_blank or has_source_isbn)
        and (not author_is_unknown or has_source_isbn)
    ):
        async def _lookup_provider_with_fallback(lookup):
            provider_traces: list[dict[str, object]] = []

            async def cached_lookup(query_isbn: str) -> dict[str, object]:
                kwargs = (
                    {"google_books_api_key": google_books_api_key}
                    if lookup is _lookup_google_books_record
                    else {}
                )
                if include_catalog_ratings and settings.community_ratings_enabled:
                    kwargs["include_ratings"] = True
                if lookup_cache is None:
                    return await lookup(title, author, client=client, isbn=query_isbn, **kwargs)
                cache_key = (
                    lookup.__name__,
                    _normalized_title(title),
                    folded_author_cache_key(author),
                    query_isbn,
                    "google-key" if google_books_api_key else "no-google-key",
                    "ratings" if kwargs.get("include_ratings") else "no-ratings",
                )
                task = lookup_cache.get(cache_key)
                if task is None:
                    task = asyncio.create_task(
                        lookup(title, author, client=client, isbn=query_isbn, **kwargs)
                    )
                    lookup_cache[cache_key] = task
                return await task

            async def lookup_record(query_isbn: str) -> dict[str, object]:
                record = await cached_lookup(query_isbn)
                # The best synopsis can be a different edition. Check the
                # exact previously accepted record before choosing metadata.
                ratings = record.get("_matched_ratings")
                if rating_provider and rating_provider_id and isinstance(ratings, dict):
                    key = (rating_provider, rating_provider_id, book_identity(title, author))
                    if key in ratings and not result.get("_catalog_rating"):
                        result["_catalog_rating"] = ratings[key]
                return record

            record = await lookup_record(source_isbn13 or source_isbn10)
            trace = record.get("_fetch_trace")
            if isinstance(trace, dict):
                provider_traces.append(trace)
            if not record.get("provider") and has_source_isbn and not author_is_unknown and not title_is_blank:
                # An ISBN miss or contradiction can still be followed by an
                # identity-verified title/author query. The ISBN result itself
                # is never accepted when its returned identifier disagrees.
                # Do not repeat a failed provider request immediately with a
                # broader query; it cannot recover from an outage in this job.
                if isinstance(trace, dict) and (
                    trace.get("status") in _CATALOG_PROVIDER_FAILURE_STATUSES
                    or trace.get("status") in google_books_access.PAUSED_STATUSES
                ):
                    return None, provider_traces
                record = await lookup_record("")
                trace = record.get("_fetch_trace")
                if isinstance(trace, dict):
                    provider_traces.append(trace)
            elif (
                prefer_isbn_cover
                and has_source_isbn
                and not author_is_unknown
                and not title_is_blank
                and not supplied_url
                and isinstance(trace, dict)
                and trace.get("query_kind") == "isbn"
                and trace.get("identifier_verified") is not True
            ):
                # A provider can return a title/author match from its ISBN
                # search without echoing the ISBN. Keep that record out of the
                # ISBN-authoritative cover path and try the broader, still
                # identity-checked lookup only when no usable source cover
                # exists.
                record = await lookup_record("")
                trace = record.get("_fetch_trace")
                if isinstance(trace, dict):
                    provider_traces.append(trace)
            if (
                record.get("provider")
                and
                expected_provider
                and record.get("provider") == expected_provider
                and expected_provider_id
                and record.get("provider_id") != expected_provider_id
            ):
                trace = record.get("_fetch_trace")
                if not (
                    isinstance(trace, dict)
                    and trace.get("query_kind") == "isbn"
                    and trace.get("identifier_verified") is True
                ):
                    return None, provider_traces
            if record.get("provider"):
                return record, provider_traces
            return None, provider_traces

        provider_outcomes = await asyncio.gather(
            _lookup_provider_with_fallback(_lookup_open_library_record),
            _lookup_provider_with_fallback(_lookup_google_books_record),
        )
        for record, provider_traces in provider_outcomes:
            traces.extend(provider_traces)
            if record is not None:
                records.append(record)

    description_records = [record for record in records if record.get("description")]
    description_record = max(
        description_records,
        key=lambda record: (
            record.get("description_kind") == "synopsis",
            len(str(record.get("description") or "")),
        ),
        default=None,
    )
    if description_record:
        description_payload = description_record.get("_source_payload", {})
        opening_sentence = (
            str(description_payload.get("opening_sentence") or "")
            if isinstance(description_payload, dict)
            else ""
        )
        result["description_candidate"] = {
            "provider": description_record.get("provider", ""),
            "provider_id": description_record.get("provider_id", ""),
            "text": description_record.get("description", ""),
            "kind": description_record.get("description_kind", ""),
            "source_field": description_record.get("description_source_field", ""),
            "opening_sentence": opening_sentence,
            "content_quality_heuristic": (
                0.5 + 0.5 * min(1.0, len(str(description_record.get("description") or "")) / 600.0)
                if description_record.get("description_kind") == "synopsis"
                else 0.5 * min(1.0, len(str(description_record.get("description") or "")) / 600.0)
            ),
            "content_quality_note": "Heuristic from field type and normalized character length; not a calibrated probability.",
        }
        source_description_matches_opening = bool(
            result["description"]
            and opening_sentence
            and _clean_metadata_text(result["description"]) == opening_sentence
        )
        same_expected_record = bool(
            expected_provider
            and expected_provider_id
            and description_record.get("provider") == expected_provider
            and description_record.get("provider_id") == expected_provider_id
        )
        should_select = needs_description or bool(
            prefer_catalog_synopsis
            and description_record.get("description_kind") == "synopsis"
            and source_description_matches_opening
            and same_expected_record
        )
        if should_select:
            result["description"] = description_record["description"]
            result["description_provider"] = description_record.get("provider", "")
            result["description_provider_id"] = description_record.get("provider_id", "")
            result["description_kind"] = description_record.get("description_kind", "")

    opening_candidates = (
        [description_record, *(record for record in records if record is not description_record)]
        if description_record
        else list(records)
    )
    for record in opening_candidates:
        record_opening = _clean_metadata_text(record.get("opening_sentence"), 1500)
        if not record_opening and isinstance(record.get("_source_payload"), dict):
            record_opening = _clean_metadata_text(record["_source_payload"].get("opening_sentence"), 1500)
        if record_opening:
            result["opening_sentence"] = record_opening
            result["opening_sentence_provider"] = record.get("provider", "")
            result["opening_sentence_provider_id"] = record.get("provider_id", "")
            break

    for record in records:
        record_preview = validate_preview_url(record.get("preview_url"))
        if record_preview:
            result["preview_url"] = record_preview
            result["preview_url_provider"] = record.get("provider", "")
            result["preview_url_provider_id"] = record.get("provider_id", "")
            break

    verified_isbn_cover_record = next(
        (
            record
            for record in records
            if record.get("cover_url")
            and isinstance(record.get("_fetch_trace"), dict)
            and record["_fetch_trace"].get("query_kind") == "isbn"
            and record["_fetch_trace"].get("identifier_verified") is True
        ),
        None,
    )
    if prefer_isbn_cover and has_source_isbn and verified_isbn_cover_record:
        result["cover_url"] = verified_isbn_cover_record["cover_url"]
        result["cover_provider"] = verified_isbn_cover_record.get("provider", "")
        result["cover_provider_id"] = verified_isbn_cover_record.get("provider_id", "")
    elif not result["cover_url"] and not (prefer_isbn_cover and has_source_isbn):
        cover_record = next((record for record in records if record.get("cover_url")), None)
        if cover_record:
            result["cover_url"] = cover_record["cover_url"]
            result["cover_provider"] = cover_record.get("provider", "")
            result["cover_provider_id"] = cover_record.get("provider_id", "")

    # Intentional precedence reversal over pure precision ranking: bounded Open
    # Library work dates (first_publish_date / first_publish_year, where
    # year-only values normalize to YYYY-01-01 with date_kind="year") rank
    # ahead of day-precision storefront edition dates (Google publishedDate,
    # Apple releaseDate), with day > month > year breaking ties within each
    # tier. For undated candidates, storing the original work date and its
    # provenance supplies first_publication_year to batch era ranking
    # (scoring.py -> ranking.py) and era buckets via release_date in
    # interaction_personalization._book_features.
    date_rank = {"day": 3, "month": 2, "year": 1}
    date_record = max(
        (record for record in records if record.get("release_date")),
        key=lambda record: (
            record.get("provider") == "openlibrary"
            and record.get("release_date_source_field") in {"first_publish_date", "first_publish_year"},
            date_rank.get(str(record.get("date_kind") or ""), 0),
        ),
        default=None,
    )
    if needs_release_date and date_record:
        result["release_date"] = date_record["release_date"]
        result["date_kind"] = date_record.get("date_kind", "")
        result["release_date_source_field"] = date_record.get("release_date_source_field", "")
        result["release_date_provider"] = date_record.get("provider", "")
        result["release_date_provider_id"] = date_record.get("provider_id", "")

    remaining_genres = max(0, METADATA_GENRE_LIMIT - len(source_genres))
    catalog_genres: list[str] = []
    genre_sources: list[dict[str, str]] = []
    for record in records:
        if not remaining_genres:
            break
        additions = _catalog_genres(record.get("genres"), limit=METADATA_GENRE_LIMIT)
        prior = len(catalog_genres)
        catalog_genres = _catalog_genres(catalog_genres + additions, limit=METADATA_GENRE_LIMIT)
        if len(catalog_genres) > prior:
            provider = str(record.get("provider") or "")
            genre_sources.append({
                "provider": provider,
                "provider_id": str(record.get("provider_id") or ""),
                "kind": "subjects",
                "source_field": "subject" if provider == "openlibrary" else "categories",
                "normalization_version": METADATA_NORMALIZATION_VERSION,
            })
            remaining_genres = max(0, METADATA_GENRE_LIMIT - len(source_genres) - len(catalog_genres))
    result["genres"] = catalog_genres
    if genre_sources:
        result["genres_provider"] = genre_sources[0]["provider"]
        result["genres_provider_id"] = genre_sources[0]["provider_id"]

    catalog_setting_places: list[str] = []
    setting_places_source: tuple[str, str] | None = None
    catalog_setting_periods: list[str] = []
    setting_periods_source: tuple[str, str] | None = None
    for record in records:
        if len(catalog_setting_places) < METADATA_SETTING_PLACE_LIMIT:
            place_additions = normalize_setting_facets(
                record.get("setting_places"), limit=METADATA_SETTING_PLACE_LIMIT
            )
            prior_places = len(catalog_setting_places)
            catalog_setting_places = normalize_setting_facets(
                catalog_setting_places + place_additions,
                limit=METADATA_SETTING_PLACE_LIMIT,
            )
            if len(catalog_setting_places) > prior_places and setting_places_source is None:
                setting_places_source = (
                    str(record.get("provider") or ""),
                    str(record.get("provider_id") or ""),
                )
        if len(catalog_setting_periods) < METADATA_SETTING_PERIOD_LIMIT:
            period_additions = normalize_setting_facets(
                record.get("setting_periods"), limit=METADATA_SETTING_PERIOD_LIMIT
            )
            prior_periods = len(catalog_setting_periods)
            catalog_setting_periods = normalize_setting_facets(
                catalog_setting_periods + period_additions,
                limit=METADATA_SETTING_PERIOD_LIMIT,
            )
            if len(catalog_setting_periods) > prior_periods and setting_periods_source is None:
                setting_periods_source = (
                    str(record.get("provider") or ""),
                    str(record.get("provider_id") or ""),
                )
    result["setting_places"] = catalog_setting_places
    if setting_places_source:
        result["setting_places_provider"] = setting_places_source[0]
        result["setting_places_provider_id"] = setting_places_source[1]
    result["setting_periods"] = catalog_setting_periods
    if setting_periods_source:
        result["setting_periods_provider"] = setting_periods_source[0]
        result["setting_periods_provider_id"] = setting_periods_source[1]

    result["page_count"], page_info = _catalog_page_count(records, source_isbn13)
    ddc_record = next(
        (record for record in records if normalize_ddc(record.get("ddc")) is not None),
        None,
    )
    if ddc_record:
        result["ddc"] = normalize_ddc(ddc_record.get("ddc"))
    lcc_record = next(
        (record for record in records if normalize_lcc(record.get("lcc")) is not None),
        None,
    )
    if lcc_record:
        result["lcc"] = normalize_lcc(lcc_record.get("lcc"))

    verified_title_record = None
    if title_is_blank and has_source_isbn:
        verified_title_record = next(
            (
                record
                for record in records
                if _clean_metadata_text(record.get("catalog_title"), 500)
                and isinstance(record.get("_fetch_trace"), dict)
                and record["_fetch_trace"].get("query_kind") == "isbn"
                and record["_fetch_trace"].get("identifier_verified") is True
            ),
            None,
        )
        if verified_title_record:
            result["resolved_title"] = _clean_metadata_text(
                verified_title_record.get("catalog_title"), 500
            )

    verified_author_record = None
    if author_is_unknown and has_source_isbn:
        verified_author_record = next(
            (
                record
                for record in records
                if not _is_unknown_cover_author(record.get("catalog_author"))
                and isinstance(record.get("_fetch_trace"), dict)
                and record["_fetch_trace"].get("query_kind") == "isbn"
                and record["_fetch_trace"].get("identifier_verified") is True
            ),
            None,
        )
        if verified_author_record:
            result["resolved_author"] = _clean_metadata_text(
                verified_author_record.get("catalog_author"), 300
            )

    primary_record = (
        description_record if result["description_provider"] else None
    ) or next(
        (record for record in records if record.get("provider") == result["genres_provider"] and record.get("provider_id") == result["genres_provider_id"]),
        None,
    ) or next(
        (record for record in records if record.get("provider") == result["cover_provider"] and record.get("provider_id") == result["cover_provider_id"]),
        None,
    ) or next(
        (record for record in records if record.get("provider") == result["release_date_provider"] and record.get("provider_id") == result["release_date_provider_id"]),
        None,
    ) or verified_title_record or verified_author_record
    if primary_record:
        result["provider"] = primary_record.get("provider", "")
        result["provider_id"] = primary_record.get("provider_id", "")
        result["work_id"] = result["provider_id"] if result["provider"] == "openlibrary" else ""
        for field in ("catalog_title", "catalog_author", "title_match", "author_match"):
            result[field] = primary_record.get(field, result[field])
    fields: dict[str, object] = {}
    if result["description_provider"]:
        fields["description"] = _field_provenance(
            str(result["description_provider"]), str(result["description_provider_id"]),
            result["description"], kind=str(result["description_kind"]),
            source_field=str(description_record.get("description_source_field", "") if description_record else ""),
        )
    if genre_sources:
        fields["genres"] = {
            "provider": genre_sources[0]["provider"],
            "provider_id": genre_sources[0]["provider_id"],
            "sources": genre_sources,
            "kind": "subjects",
            "source_field": "subject" if genre_sources[0]["provider"] == "openlibrary" else "categories",
            "value_sha256": hashlib.sha256(json.dumps(catalog_genres, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest(),
            "normalization_version": METADATA_NORMALIZATION_VERSION,
        }
    if result["cover_provider"]:
        fields["cover_url"] = _field_provenance(
            str(result["cover_provider"]), str(result["cover_provider_id"]), result["cover_url"],
            kind="cover", source_field="cover_i" if result["cover_provider"] == "openlibrary" else "imageLinks",
        )
    if result["release_date_provider"]:
        fields["release_date"] = _field_provenance(
            str(result["release_date_provider"]), str(result["release_date_provider_id"]), result["release_date"],
            kind=str(result["date_kind"]), source_field=str(result["release_date_source_field"] or ""),
        )
    if result["setting_places_provider"]:
        fields["setting_places"] = _field_provenance(
            str(result["setting_places_provider"]),
            str(result["setting_places_provider_id"]),
            result["setting_places"],
            kind="subject_places",
            source_field="place",
        )
    if result["setting_periods_provider"]:
        fields["setting_periods"] = _field_provenance(
            str(result["setting_periods_provider"]),
            str(result["setting_periods_provider_id"]),
            result["setting_periods"],
            kind="subject_times",
            source_field="time",
        )
    if result["opening_sentence"] and result["opening_sentence_provider"]:
        fields["opening_sentence"] = _field_provenance(
            str(result["opening_sentence_provider"]),
            str(result["opening_sentence_provider_id"]),
            result["opening_sentence"],
            kind="opening_sentence",
            source_field="first_sentence",
        )
    if result["preview_url"] and result["preview_url_provider"]:
        fields["preview_url"] = _field_provenance(
            str(result["preview_url_provider"]),
            str(result["preview_url_provider_id"]),
            result["preview_url"],
            kind="preview_url",
            source_field="previewLink",
        )
    provenance = {
        "fetched_at": _utc_now(),
        "normalization_version": METADATA_NORMALIZATION_VERSION,
        "fields": fields,
        "fetch_trace": traces,
        "source_payloads": [
            {"provider": record.get("provider", ""), "provider_id": record.get("provider_id", ""), "payload": record.get("_source_payload", {})}
            for record in records
        ],
    }
    _record_page_source(provenance, result["page_count"], page_info)
    result["metadata_provenance"] = provenance
    result["cover_url"] = result["cover_url"] or placeholder_cover_url(title, author)
    return result


def _extract_openlibrary_author_refs(payload: object) -> tuple[list[str], list[str]]:
    """Extract inline author names and canonical Open Library author keys."""

    if not isinstance(payload, dict):
        return [], []
    inline_names: list[str] = []
    seen_names: set[str] = set()
    author_keys: list[str] = []
    seen_keys: set[str] = set()

    def add_name(raw_name: object) -> None:
        cleaned = _clean_metadata_text(raw_name, 200)
        key = cleaned.casefold()
        if cleaned and key not in seen_names:
            seen_names.add(key)
            inline_names.append(cleaned)

    def add_key(raw_key: object) -> None:
        key_str = str(raw_key or "").strip()
        if re.fullmatch(r"/authors/OL\d+A", key_str) and key_str not in seen_keys:
            seen_keys.add(key_str)
            author_keys.append(key_str)

    raw_author_names = payload.get("author_name")
    if isinstance(raw_author_names, str):
        add_name(raw_author_names)
    elif isinstance(raw_author_names, (list, tuple)):
        for item in raw_author_names:
            add_name(item)

    raw_authors = payload.get("authors")
    if isinstance(raw_authors, (list, tuple)):
        for entry in raw_authors:
            if isinstance(entry, str):
                if entry.startswith("/authors/"):
                    add_key(entry)
                else:
                    add_name(entry)
            elif isinstance(entry, dict):
                add_name(entry.get("name") or entry.get("personal_name"))
                add_key(entry.get("key"))
                nested = entry.get("author")
                if isinstance(nested, dict):
                    add_name(nested.get("name") or nested.get("personal_name"))
                    add_key(nested.get("key"))
                elif isinstance(nested, str):
                    add_key(nested)

    return inline_names, author_keys[:8]


async def _request_openlibrary_catalog_json(
    client: httpx.AsyncClient,
    path: str,
) -> httpx.Response:
    if isinstance(getattr(client, "_transport", None), httpx.MockTransport):
        return await _openlibrary_request(client, f"{OPEN_LIBRARY_WEB}{path}")
    from . import ingestion

    return await ingestion._request_openlibrary_json(
        client,
        path,
        raise_for_status=False,
    )


async def resolve_openlibrary_work_metadata(
    work_id: str,
    title: str = "",
    author: str = "",
    *,
    client: httpx.AsyncClient | None = None,
) -> dict[str, object]:
    """Fetch metadata for a previously verified Open Library work ID only."""

    result: dict[str, object] = {
        "cover_url": "",
        "description": "",
        "release_date": "",
        "release_date_source_field": "",
        "date_kind": "",
        "genres": [],
        "setting_places": [],
        "setting_periods": [],
        "provider": "openlibrary",
        "provider_id": work_id,
        "work_id": work_id,
        "catalog_title": "",
        "catalog_author": "",
        "title_match": 1.0,
        "author_match": 1.0,
        "description_provider": "",
        "description_provider_id": "",
        "description_kind": "",
        "opening_sentence": "",
        "opening_sentence_provider": "",
        "opening_sentence_provider_id": "",
        "preview_url": "",
        "preview_url_provider": "",
        "preview_url_provider_id": "",
        "genres_provider": "",
        "genres_provider_id": "",
        "setting_places_provider": "",
        "setting_places_provider_id": "",
        "setting_periods_provider": "",
        "setting_periods_provider_id": "",
        "cover_provider": "",
        "cover_provider_id": "",
        "release_date_provider": "",
        "release_date_provider_id": "",
    }
    if not re.fullmatch(r"/works/OL\d+W", str(work_id or "")):
        result["metadata_provenance"] = {
            "fetched_at": _utc_now(),
            "normalization_version": METADATA_NORMALIZATION_VERSION,
            "fields": {},
            "fetch_trace": [{"provider": "openlibrary", "status": "invalid_work_id"}],
            "source_payloads": [],
        }
        return result

    fetched_at = _utc_now()
    trace: dict[str, object] = {
        "provider": "openlibrary",
        "provider_id": work_id,
        "fetched_at": fetched_at,
        "query_kind": "verified_work_id",
        "status": "request_error",
    }
    traces: list[dict[str, object]] = [trace]
    payload: object = None
    resolved_authors: list[str] = []

    async def _fetch_with(active_client: httpx.AsyncClient) -> None:
        nonlocal payload, resolved_authors
        try:
            response = await _request_openlibrary_catalog_json(
                active_client,
                f"{work_id}.json",
            )
            trace["http_status"] = response.status_code
            if response.is_error:
                trace["status"] = _classify_catalog_http_error(response)
                return
            try:
                payload = response.json()
            except ValueError:
                payload = None
                trace["status"] = "invalid_json"
                return
        except Exception as exc:
            trace["error_type"] = type(exc).__name__
            return

        if not isinstance(payload, dict) or str(payload.get("key") or "") != work_id:
            return

        inline_authors, author_keys = _extract_openlibrary_author_refs(payload)
        resolved_authors = list(inline_authors)
        seen_authors = {item.casefold() for item in resolved_authors}
        for author_key in author_keys:
            author_trace: dict[str, object] = {
                "provider": "openlibrary",
                "provider_id": author_key,
                "fetched_at": _utc_now(),
                "query_kind": "verified_work_author",
                "status": "request_error",
            }
            try:
                author_resp = await _request_openlibrary_catalog_json(
                    active_client,
                    f"{author_key}.json",
                )
                author_trace["http_status"] = author_resp.status_code
                if author_resp.is_error:
                    author_trace["status"] = _classify_catalog_http_error(author_resp)
                    traces.append(author_trace)
                    continue
                try:
                    author_payload = author_resp.json()
                except ValueError:
                    author_trace["status"] = "invalid_json"
                    traces.append(author_trace)
                    continue
                if isinstance(author_payload, dict):
                    author_name = _clean_metadata_text(
                        author_payload.get("name") or author_payload.get("personal_name"),
                        200,
                    )
                    if author_name and author_name.casefold() not in seen_authors:
                        seen_authors.add(author_name.casefold())
                        resolved_authors.append(author_name)
                    author_trace["status"] = "matched" if author_name else "no_match"
                else:
                    author_trace["status"] = "invalid_response"
                traces.append(author_trace)
            except Exception as exc:
                author_trace["error_type"] = type(exc).__name__
                traces.append(author_trace)

    if client is None:
        async with metadata_client() as owned_client:
            await _fetch_with(owned_client)
    else:
        await _fetch_with(client)

    fields: dict[str, object] = {}
    source_payloads: list[dict[str, object]] = []
    if isinstance(payload, dict):
        returned_id = str(payload.get("key") or "")
        trace["returned_work_id"] = returned_id
        if returned_id != work_id:
            trace["status"] = "work_id_mismatch"
        else:
            catalog_title = _clean_metadata_text(payload.get("title"), 500)
            catalog_author = _clean_metadata_text(", ".join(resolved_authors), 300)
            wanted_title = _normalized_title(title)
            wanted_author = str(author or "").strip()
            title_match = (
                1.0
                if not wanted_title or _title_matches(title, catalog_title)
                else 0.0
            )
            author_match = (
                1.0
                if not wanted_author
                or (bool(resolved_authors) and _author_matches(wanted_author, resolved_authors))
                else 0.0
            )
            synopsis = _clean_metadata_text(payload.get("description"))
            opening_sentence = _clean_metadata_text(payload.get("first_sentence"), 1500)
            description = synopsis or opening_sentence
            description_kind = "synopsis" if synopsis else "opening_sentence" if opening_sentence else ""
            release_date, date_kind, release_date_source_field = _openlibrary_publication_date(payload)
            raw_covers = payload.get("covers") or []
            cover_url = ""
            if isinstance(raw_covers, list):
                cover_url = next((cover_url_from_open_library(value) for value in raw_covers if cover_url_from_open_library(value)), "")
            raw_subjects = payload.get("subjects")
            guard_title = title or catalog_title
            if catalog_derivative_subjects_conflict(guard_title, raw_subjects):
                genres = []
                trace["rejected_derivative_subject_count"] = 1
            else:
                genres = _catalog_genres(raw_subjects, limit=METADATA_GENRE_LIMIT)
                trace["rejected_derivative_subject_count"] = 0
            work_series_tags = extract_series_subjects(raw_subjects)
            work_subject_ddc, work_subject_lcc = extract_classification_subjects(raw_subjects)
            work_ddc = extract_openlibrary_ddc(payload.get("dewey_number")) or normalize_ddc(work_subject_ddc)
            work_lcc = extract_openlibrary_lcc(payload.get("lc_classifications")) or normalize_lcc(work_subject_lcc)
            setting_places = normalize_setting_facets(
                payload.get("subject_places"), limit=METADATA_SETTING_PLACE_LIMIT
            )
            setting_periods = normalize_setting_facets(
                payload.get("subject_times"), limit=METADATA_SETTING_PERIOD_LIMIT
            )
            result.update({
                "catalog_title": catalog_title,
                "catalog_author": catalog_author,
                "title_match": title_match,
                "author_match": author_match,
                "description": description,
                "description_provider": "openlibrary" if description else "",
                "description_provider_id": work_id if description else "",
                "description_kind": description_kind,
                "opening_sentence": opening_sentence,
                "opening_sentence_provider": "openlibrary" if opening_sentence else "",
                "opening_sentence_provider_id": work_id if opening_sentence else "",
                "release_date": release_date or "",
                "release_date_source_field": release_date_source_field if release_date else "",
                "date_kind": date_kind or "",
                "genres": genres,
                "genres_provider": "openlibrary" if genres else "",
                "genres_provider_id": work_id if genres else "",
                "setting_places": setting_places,
                "setting_places_provider": "openlibrary" if setting_places else "",
                "setting_places_provider_id": work_id if setting_places else "",
                "setting_periods": setting_periods,
                "setting_periods_provider": "openlibrary" if setting_periods else "",
                "setting_periods_provider_id": work_id if setting_periods else "",
                "ddc": work_ddc,
                "lcc": work_lcc,
                "cover_url": cover_url,
                "cover_provider": "openlibrary" if cover_url else "",
                "cover_provider_id": work_id if cover_url else "",
                "release_date_provider": "openlibrary" if release_date else "",
                "release_date_provider_id": work_id if release_date else "",
            })
            if description:
                fields["description"] = _field_provenance(
                    "openlibrary", work_id, description, kind=description_kind,
                    source_field="description" if synopsis else "first_sentence",
                )
            if opening_sentence:
                fields["opening_sentence"] = _field_provenance(
                    "openlibrary", work_id, opening_sentence, kind="opening_sentence",
                    source_field="first_sentence",
                )
            if genres:
                fields["genres"] = _field_provenance(
                    "openlibrary", work_id, genres, kind="subjects", source_field="subjects",
                )
            if setting_places:
                fields["setting_places"] = _field_provenance(
                    "openlibrary", work_id, setting_places, kind="subject_places", source_field="subject_places",
                )
            if setting_periods:
                fields["setting_periods"] = _field_provenance(
                    "openlibrary", work_id, setting_periods, kind="subject_times", source_field="subject_times",
                )
            if cover_url:
                fields["cover_url"] = _field_provenance("openlibrary", work_id, cover_url, kind="cover", source_field="covers")
            if release_date:
                fields["release_date"] = _field_provenance(
                    "openlibrary", work_id, release_date, kind=date_kind or "", source_field=release_date_source_field,
                )
            trace["status"] = "matched"
            trace["available_fields"] = [
                field
                for field in (
                    "description",
                    "opening_sentence",
                    "genres",
                    "setting_places",
                    "setting_periods",
                    "cover_url",
                    "release_date",
                )
                if result.get(field)
            ]
            work_payload: dict[str, object] = {
                "key": returned_id,
                "title": catalog_title,
                "authors": resolved_authors,
                "description": synopsis,
                "opening_sentence": opening_sentence,
                "genres": genres,
                "publication_date": _clean_metadata_text(payload.get(release_date_source_field), 40) if release_date else "",
                "publication_date_source_field": release_date_source_field if release_date else "",
                "cover_ids": [str(value)[:40] for value in raw_covers[:8]] if isinstance(raw_covers, list) else [],
            }
            if setting_places:
                work_payload["setting_places"] = setting_places
            if setting_periods:
                work_payload["setting_periods"] = setting_periods
            if work_series_tags:
                work_payload["series_tags"] = work_series_tags
            source_payloads.append({
                "provider": "openlibrary",
                "provider_id": work_id,
                "payload": _bounded_source_payload(work_payload),
            })
    result["metadata_provenance"] = {
        "fetched_at": fetched_at,
        "normalization_version": METADATA_NORMALIZATION_VERSION,
        "fields": fields,
        "fetch_trace": traces,
        "source_payloads": source_payloads,
    }
    return result


def fallback_cover_url(
    title: str,
    author: str,
    supplied: object = "",
    source_url: str | Iterable[str] = "",
    feed_url: str | Iterable[str] = "",
) -> str:
    """Synchronous, network-free fallback for API responses and bootstrapping."""

    return _usable_cover_url(supplied, source_url, feed_url) or placeholder_cover_url(title, author)


async def validate_google_books_api_key(
    api_key: str,
    client: httpx.AsyncClient | None = None,
) -> dict[str, str]:
    """Verify a non-empty Google Books API key without blocking on transient outages."""

    key = str(api_key or "").strip()
    if not key:
        raise ValueError("Enter a Google Books API key.")

    def _scrub(text: object) -> str:
        cleaned = str(text or "").replace(key, "[redacted]")
        return safe_error_message(cleaned, limit=240)

    params = {"q": "intitle:dune", "maxResults": 1, "key": key}
    try:
        if client is None:
            async with metadata_client() as owned_client:
                response = await stream_response_async(
                    owned_client,
                    "GET",
                    GOOGLE_BOOKS_SEARCH,
                    params=params,
                    max_bytes=settings.source_max_bytes,
                    allowed_content_types=JSON_CONTENT_TYPES,
                    allow_missing_content_type=True,
                    raise_for_status=False,
                    content_type_error="Google Books returned an unsupported content type",
                    size_error="Google Books response is too large",
                )
        else:
            response = await stream_response_async(
                client,
                "GET",
                GOOGLE_BOOKS_SEARCH,
                params=params,
                max_bytes=settings.source_max_bytes,
                allowed_content_types=JSON_CONTENT_TYPES,
                allow_missing_content_type=True,
                raise_for_status=False,
                content_type_error="Google Books returned an unsupported content type",
                size_error="Google Books response is too large",
            )
    except httpx.HTTPError as exc:
        return {
            "status": "deferred",
            "warning": f"Could not reach Google Books right now ({_scrub(exc)}); key saved for later use.",
        }
    except ResponseBoundsError:
        return {
            "status": "deferred",
            "warning": "Google Books returned an unexpected verification response; key saved.",
        }

    try:
        payload = response.json()
    except ValueError:
        payload = None

    detail = ""
    if isinstance(payload, dict) and isinstance(payload.get("error"), dict):
        detail = _scrub(payload["error"].get("message") or "").strip()

    error_kind = _classify_catalog_http_error(response) if response.is_error else ""
    if error_kind == "credential_error":
        raise ValueError(
            f"Google Books rejected the API key (HTTP {response.status_code})."
            if not detail
            else f"Google Books rejected the API key (HTTP {response.status_code}: {detail})"
        )
    if error_kind == "rate_limited":
        return {
            "status": "deferred",
            "warning": f"Google Books rate-limited live verification (HTTP {response.status_code}); key saved.",
        }
    if response.is_error:
        return {
            "status": "deferred",
            "warning": f"Google Books returned HTTP {response.status_code} during live verification; key saved.",
        }
    if not isinstance(payload, dict) or "error" in payload:
        return {
            "status": "deferred",
            "warning": "Google Books returned an unexpected verification response; key saved.",
        }
    return {"status": "verified", "warning": ""}


def _extract_publish_year(release_date: str | None, fallback_year: object = None) -> int | None:
    max_year = _max_work_publication_year()
    if release_date:
        match = re.match(r"^(\d{4})", str(release_date).strip())
        if match:
            year = int(match.group(1))
            if _MIN_WORK_PUBLICATION_YEAR <= year <= max_year:
                return year
    if isinstance(fallback_year, int) and _MIN_WORK_PUBLICATION_YEAR <= fallback_year <= max_year:
        return fallback_year
    if isinstance(fallback_year, str) and fallback_year.strip().isdigit():
        year = int(fallback_year.strip())
        if _MIN_WORK_PUBLICATION_YEAR <= year <= max_year:
            return year
    return None


def _normalized_openlibrary_work_id(raw_key: object) -> str:
    text = str(raw_key or "").strip()
    if not text:
        return ""
    match = re.search(r"(OL\d+W)", text, re.IGNORECASE)
    return match.group(1).upper() if match else ""


async def _search_open_library_matches(
    query: str,
    *,
    isbn_query: str,
    limit: int,
    client: httpx.AsyncClient,
) -> list[dict[str, object]]:
    params: dict[str, object] = {
        ("isbn" if isbn_query else "q"): isbn_query or query[:300],
        "limit": max(limit, 8),
        "fields": "key,title,author_name,cover_i,first_publish_year,first_publish_date,first_sentence,description,subject,isbn,isbn13",
    }
    try:
        response = await _openlibrary_request(client, OPEN_LIBRARY_SEARCH, params=params)
        if response.is_error:
            return []
        payload = response.json()
    except Exception:
        return []
    docs = payload.get("docs", []) if isinstance(payload, dict) else []
    if not isinstance(docs, list):
        return []
    results: list[dict[str, object]] = []
    for doc in docs:
        if not isinstance(doc, dict):
            continue
        catalog_title = _clean_metadata_text(doc.get("title"), 300)
        if not catalog_title:
            continue
        returned_isbns = [doc.get("isbn13"), doc.get("isbn")]
        if isbn_query:
            evidence, _verified = _isbn_identifier_evidence(isbn_query, returned_isbns)
            if evidence == "mismatch":
                continue
        isbn13, isbn10 = isbn_parts(doc.get("isbn13"), doc.get("isbn"))
        if isbn_query and not isbn13 and not isbn10:
            isbn13, isbn10 = isbn_parts(isbn_query)
        catalog_author = _author_display(doc.get("author_name")) or "Unknown author"
        release_date, date_kind, _source_field = _openlibrary_publication_date(doc)
        synopsis = _clean_metadata_text(doc.get("description"))
        opening_sentence = _clean_metadata_text(doc.get("first_sentence"), 1500)
        description = synopsis or opening_sentence
        provider_id = str(doc.get("key") or "").strip()
        results.append({
            "title": catalog_title,
            "author": catalog_author,
            "description": description,
            "opening_sentence": opening_sentence,
            "cover_url": cover_url_from_open_library(doc.get("cover_i")),
            "genres": _catalog_genres(doc.get("subject"), limit=METADATA_GENRE_LIMIT),
            "release_date": release_date or None,
            "date_kind": date_kind or "unknown",
            "publish_year": _extract_publish_year(release_date, doc.get("first_publish_year")),
            "isbn13": isbn13,
            "isbn10": isbn10,
            "provider": "openlibrary",
            "provider_id": provider_id,
            "openlibrary_work_id": _normalized_openlibrary_work_id(provider_id),
        })
    return results


async def _search_google_books_matches(
    query: str,
    *,
    isbn_query: str,
    limit: int,
    client: httpx.AsyncClient,
    google_books_api_key: str = "",
) -> list[dict[str, object]]:
    if not google_books_access.available(google_books_api_key):
        return []
    params: dict[str, object] = {
        "q": f"isbn:{isbn_query}" if isbn_query else query[:300],
        "maxResults": max(limit, 8),
        "key": google_books_api_key,
    }
    try:
        response = await stream_response_async(
            client,
            "GET",
            GOOGLE_BOOKS_SEARCH,
            params=params,
            max_bytes=settings.source_max_bytes,
            allowed_content_types=JSON_CONTENT_TYPES,
            allow_missing_content_type=True,
            raise_for_status=False,
            content_type_error="Google Books returned an unsupported content type",
            size_error="Google Books response is too large",
        )
        if google_books_access.note_quota_response(google_books_api_key, response):
            return []
        if response.is_error:
            return []
        payload = response.json()
    except Exception:
        return []
    items = payload.get("items", []) if isinstance(payload, dict) else []
    if not isinstance(items, list):
        return []
    results: list[dict[str, object]] = []
    for item in items:
        info = item.get("volumeInfo", {}) if isinstance(item, dict) else {}
        if not isinstance(info, dict):
            continue
        catalog_title = _clean_metadata_text(info.get("title"), 300)
        if not catalog_title:
            continue
        identifiers = [
            value.get("identifier")
            for value in info.get("industryIdentifiers", [])
            if isinstance(value, dict) and value.get("type") in {"ISBN_10", "ISBN_13"}
        ]
        if isbn_query:
            evidence, _verified = _isbn_identifier_evidence(isbn_query, identifiers)
            if evidence == "mismatch":
                continue
        isbn13, isbn10 = isbn_parts(*identifiers)
        if isbn_query and not isbn13 and not isbn10:
            isbn13, isbn10 = isbn_parts(isbn_query)
        catalog_author = _author_display(info.get("authors")) or "Unknown author"
        release_date, date_kind = _publication_date(info.get("publishedDate"))
        results.append({
            "title": catalog_title,
            "author": catalog_author,
            "description": _clean_metadata_text(info.get("description")),
            "preview_url": google_books_preview_url(item),
            "cover_url": _google_cover_url(info.get("imageLinks")),
            "genres": _catalog_genres(info.get("categories"), limit=METADATA_GENRE_LIMIT),
            "release_date": release_date or None,
            "date_kind": date_kind or "unknown",
            "publish_year": _extract_publish_year(release_date),
            "isbn13": isbn13,
            "isbn10": isbn10,
            "provider": "google_books",
            "provider_id": str(item.get("id") or "").strip(),
            "openlibrary_work_id": "",
        })
    return results


def _merge_catalog_match(target: dict[str, object], incoming: dict[str, object]) -> None:
    if not target.get("cover_url") and incoming.get("cover_url"):
        target["cover_url"] = incoming["cover_url"]
    if len(str(incoming.get("description") or "")) > len(str(target.get("description") or "")):
        target["description"] = incoming["description"]
    if not target.get("genres") and incoming.get("genres"):
        target["genres"] = list(incoming["genres"])  # type: ignore[arg-type]
    if not target.get("release_date") and incoming.get("release_date"):
        target["release_date"] = incoming["release_date"]
        target["date_kind"] = incoming.get("date_kind") or "unknown"
    if target.get("publish_year") is None and incoming.get("publish_year") is not None:
        target["publish_year"] = incoming["publish_year"]
    if not target.get("isbn13") and incoming.get("isbn13"):
        target["isbn13"] = incoming["isbn13"]
    if not target.get("isbn10") and incoming.get("isbn10"):
        target["isbn10"] = incoming["isbn10"]
    if not target.get("openlibrary_work_id") and incoming.get("openlibrary_work_id"):
        target["openlibrary_work_id"] = incoming["openlibrary_work_id"]
    if not target.get("ddc") and incoming.get("ddc"):
        target["ddc"] = incoming["ddc"]
    if not target.get("lcc") and incoming.get("lcc"):
        target["lcc"] = incoming["lcc"]
    if target.get("author") == "Unknown author" and incoming.get("author") not in ("", "Unknown author"):
        target["author"] = incoming["author"]


async def search_catalog_books(
    query: str,
    *,
    limit: int = 5,
    client: httpx.AsyncClient | None = None,
    google_books_api_key: str = "",
) -> list[dict[str, object]]:
    """Search Open Library and Google Books and return up to ``limit`` normalized matches."""
    cleaned_query = " ".join(str(query or "").split()).strip()
    if not cleaned_query:
        return []
    bounded_limit = max(1, min(int(limit), 10))
    isbn13_q, isbn10_q = isbn_parts(cleaned_query)
    isbn_query = isbn13_q or isbn10_q

    async def _run(active_client: httpx.AsyncClient) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
        ol_matches, gb_matches = await asyncio.gather(
            _search_open_library_matches(
                cleaned_query,
                isbn_query=isbn_query,
                limit=bounded_limit,
                client=active_client,
            ),
            _search_google_books_matches(
                cleaned_query,
                isbn_query=isbn_query,
                limit=bounded_limit,
                client=active_client,
                google_books_api_key=google_books_api_key,
            ),
        )
        return ol_matches, gb_matches

    if client is None:
        async with metadata_client() as owned_client:
            ol_matches, gb_matches = await _run(owned_client)
    else:
        ol_matches, gb_matches = await _run(client)

    deduped: list[dict[str, object]] = []
    by_isbn: dict[str, dict[str, object]] = {}
    by_title_author: dict[tuple[str, str], dict[str, object]] = {}

    for match in [*ol_matches, *gb_matches]:
        m_isbn13 = str(match.get("isbn13") or "")
        m_isbn10 = str(match.get("isbn10") or "")
        title_key = _normalized_title(str(match.get("title") or ""))
        author_raw = str(match.get("author") or "")
        author_key = "" if _is_unknown_cover_author(author_raw) else " ".join(author_raw.casefold().split())
        ta_key = (title_key, author_key)

        existing = (
            (by_isbn.get(m_isbn13) if m_isbn13 else None)
            or (by_isbn.get(m_isbn10) if m_isbn10 else None)
            or (by_title_author.get(ta_key) if title_key else None)
        )
        if existing is not None:
            _merge_catalog_match(existing, match)
            if m_isbn13:
                by_isbn.setdefault(m_isbn13, existing)
            if m_isbn10:
                by_isbn.setdefault(m_isbn10, existing)
            continue

        entry = dict(match)
        deduped.append(entry)
        if m_isbn13:
            by_isbn[m_isbn13] = entry
        if m_isbn10:
            by_isbn[m_isbn10] = entry
        if title_key:
            by_title_author[ta_key] = entry

    return deduped[:bounded_limit]


def _normalized_cover_dedupe_key(url: str) -> str:
    parsed = _parse_cover_url(url)
    if parsed is None:
        return url.strip()
    normalized = parsed.copy_with(
        scheme=parsed.scheme.casefold(),
        host=(parsed.host or "").casefold().rstrip("."),
        fragment=None,
    )
    return str(normalized)


async def _fetch_openlibrary_work_covers(
    work_id: str,
    client: httpx.AsyncClient,
    *,
    limit: int = 12,
) -> list[dict[str, object]]:
    """Fetch all valid cover artwork URLs listed on an Open Library work record."""
    normalized_id = _normalized_openlibrary_work_id(work_id)
    if not normalized_id:
        return []
    canonical_work_path = f"/works/{normalized_id}"
    try:
        response = await _openlibrary_request(
            client, f"{OPEN_LIBRARY_WEB}{canonical_work_path}.json"
        )
        if response.is_error:
            return []
        payload = response.json()
    except Exception:
        return []
    if not isinstance(payload, dict):
        return []
    raw_covers = payload.get("covers")
    if not isinstance(raw_covers, list):
        return []
    work_title = _clean_metadata_text(payload.get("title"), 300)
    results: list[dict[str, object]] = []
    for raw_cover_id in raw_covers:
        cover_url = cover_url_from_open_library(raw_cover_id)
        if not cover_url or is_weak_cover_url(cover_url):
            continue
        results.append(
            {
                "cover_url": cover_url,
                "provider": "openlibrary",
                "provider_id": canonical_work_path,
                "label": "Open Library edition",
                "title": work_title,
                "author": "",
                "isbn": None,
                "publish_year": None,
            }
        )
        if len(results) >= limit:
            break
    return results


async def search_alternate_covers(
    query: str = "",
    *,
    title: str = "",
    author: str = "",
    isbn: str = "",
    openlibrary_work_id: str = "",
    limit: int = 12,
    client: httpx.AsyncClient | None = None,
    google_books_api_key: str = "",
) -> list[dict[str, object]]:
    """Return deduplicated alternate edition cover URLs from Open Library and Google Books."""
    cleaned_query = " ".join(str(query or "").split()).strip()
    cleaned_title = " ".join(str(title or "").split()).strip()
    cleaned_author = " ".join(str(author or "").split()).strip()
    cleaned_isbn = str(isbn or "").strip()
    cleaned_work_id = _normalized_openlibrary_work_id(openlibrary_work_id)
    bounded_limit = max(1, min(int(limit), 24))

    isbn13_q, isbn10_q = isbn_parts(cleaned_isbn or cleaned_query)
    isbn_query = isbn13_q or isbn10_q
    effective_query = (
        cleaned_query
        or isbn_query
        or " ".join(part for part in (cleaned_title, cleaned_author) if part).strip()
    )
    if not effective_query and not cleaned_work_id:
        return []

    async def _run(active_client: httpx.AsyncClient) -> list[dict[str, object]]:
        work_covers: list[dict[str, object]] = []
        if cleaned_work_id:
            work_covers = await _fetch_openlibrary_work_covers(
                cleaned_work_id,
                active_client,
                limit=bounded_limit,
            )
        ol_matches: list[dict[str, object]] = []
        gb_matches: list[dict[str, object]] = []
        if effective_query:
            ol_matches, gb_matches = await asyncio.gather(
                _search_open_library_matches(
                    effective_query,
                    isbn_query=isbn_query,
                    limit=min(bounded_limit, 10),
                    client=active_client,
                ),
                _search_google_books_matches(
                    effective_query,
                    isbn_query=isbn_query,
                    limit=min(bounded_limit, 10),
                    client=active_client,
                    google_books_api_key=google_books_api_key,
                ),
            )
        # If no explicit Open Library work ID was supplied, expand the top
        # matching Open Library work so readers see all edition covers for it.
        if not cleaned_work_id and ol_matches:
            for match in ol_matches:
                candidate_work_id = _normalized_openlibrary_work_id(
                    match.get("openlibrary_work_id") or match.get("provider_id")
                )
                if not candidate_work_id:
                    continue
                if cleaned_title and not _title_matches(
                    cleaned_title, match.get("title")
                ):
                    continue
                work_covers = await _fetch_openlibrary_work_covers(
                    candidate_work_id,
                    active_client,
                    limit=bounded_limit,
                )
                if work_covers:
                    break

        combined: list[dict[str, object]] = []
        seen_urls: set[str] = set()

        def _append_option(
            raw_url: object,
            *,
            provider: str,
            provider_id: str = "",
            label: str = "",
            item_title: object = "",
            item_author: object = "",
            item_isbn: object = None,
            publish_year: object = None,
        ) -> None:
            if len(combined) >= bounded_limit:
                return
            safe_url = safe_cover_url(raw_url)
            if not safe_url or is_weak_cover_url(safe_url):
                return
            dedupe_key = _normalized_cover_dedupe_key(safe_url)
            if dedupe_key in seen_urls:
                return
            seen_urls.add(dedupe_key)
            combined.append(
                {
                    "cover_url": safe_url,
                    "provider": provider,
                    "provider_id": provider_id,
                    "label": label,
                    "title": str(item_title or "").strip(),
                    "author": str(item_author or "").strip(),
                    "isbn": str(item_isbn or "").strip() or None,
                    "publish_year": publish_year if isinstance(publish_year, int) else None,
                }
            )

        for option in work_covers:
            _append_option(
                option.get("cover_url"),
                provider="openlibrary",
                provider_id=str(option.get("provider_id") or ""),
                label=str(option.get("label") or "Open Library edition"),
                item_title=option.get("title") or cleaned_title,
                item_author=option.get("author") or cleaned_author,
                item_isbn=option.get("isbn"),
                publish_year=option.get("publish_year"),
            )
        for match in ol_matches:
            _append_option(
                match.get("cover_url"),
                provider="openlibrary",
                provider_id=str(match.get("provider_id") or ""),
                label="Open Library",
                item_title=match.get("title"),
                item_author=match.get("author"),
                item_isbn=match.get("isbn13") or match.get("isbn10"),
                publish_year=match.get("publish_year"),
            )
        for match in gb_matches:
            _append_option(
                match.get("cover_url"),
                provider="google_books",
                provider_id=str(match.get("provider_id") or ""),
                label="Google Books",
                item_title=match.get("title"),
                item_author=match.get("author"),
                item_isbn=match.get("isbn13") or match.get("isbn10"),
                publish_year=match.get("publish_year"),
            )
        return combined

    if client is None:
        async with metadata_client() as owned_client:
            return await _run(owned_client)
    return await _run(client)


