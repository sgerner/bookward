"""OPML 1.0/2.0 subscription import, validation, batch registration, and export."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
import contextvars
from datetime import UTC, datetime
from email.utils import format_datetime
import json
import re
import sqlite3
from typing import Any, Literal
from urllib.parse import urlparse, urlsplit, urlunsplit
import xml.etree.ElementTree as ET

from fastapi import HTTPException
from pydantic import HttpUrl, TypeAdapter, ValidationError

from .database import DEFAULT_SOURCE_URLS, rows, transaction
from .ingestion import normalize_source_filters
from .jobs import enqueue_job
from .security import redact_url, safe_error_message
from . import security

OPML_MAX_BYTES = 2_000_000
OPML_MAX_UNIQUE_FEEDS = 250
OPML_MAX_SKIP_REASONS = 25
OPML_MAX_OUTLINES = 5_000
OPML_DNS_CONCURRENCY = 16
OPML_FILENAME = "bookward-sources.opml"

_HTTP_URL_ADAPTER = TypeAdapter(HttpUrl)
_DEFAULT_VALIDATE_PUBLIC_URL = security.validate_public_url
_RAW_DTD_OR_ENTITY_RE = re.compile(rb"<!\s*(?:doctype|entity)\b", re.IGNORECASE)
_TEXT_DTD_OR_ENTITY_RE = re.compile(r"<!\s*(?:doctype|entity)\b", re.IGNORECASE)
_XML_DECL_ENCODING_RE = re.compile(
    rb"^\s*<\?xml\s+[^>]*?\bencoding\s*=\s*['\"]([A-Za-z0-9._-]+)['\"][^>]*?\?>",
    re.IGNORECASE,
)
_VALID_XML_PROLOG_ENCODING_RE = re.compile(
    r"^(\s*<\?xml\s+version\s*=\s*['\"]1\.[01]['\"]\s+encoding\s*=\s*['\"])"
    r"[A-Za-z0-9._-]+"
    r"(['\"](?:\s+standalone\s*=\s*['\"](?:yes|no)['\"])?\s*\?>)",
    re.IGNORECASE,
)
_XML_ILLEGAL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_SINGLE_BYTE_ENCODINGS = {
    "iso-8859-1": "iso-8859-1",
    "iso8859-1": "iso-8859-1",
    "latin-1": "iso-8859-1",
    "latin1": "iso-8859-1",
    "windows-1252": "cp1252",
    "cp1252": "cp1252",
    "us-ascii": "ascii",
    "ascii": "ascii",
}


class OPMLTooLargeError(ValueError):
    """Raised when an uploaded OPML payload exceeds OPML_MAX_BYTES."""


def _local_tag(tag: object) -> str:
    raw = str(tag or "")
    if "}" in raw:
        raw = raw.rsplit("}", 1)[-1]
    return raw.strip().lower()


def _clean_outline_title(raw: object) -> str:
    text = _XML_ILLEGAL_CHARS_RE.sub(" ", str(raw or ""))
    text = re.sub(r"\s+", " ", text).strip()
    return text[:100].strip()


def _sanitize_xml_text(raw: object) -> str:
    return _XML_ILLEGAL_CHARS_RE.sub("", str(raw or ""))


def _decode_opml_xml(content: bytes) -> str:
    if len(content) > OPML_MAX_BYTES:
        raise OPMLTooLargeError("OPML file is larger than 2 MB")
    if not content or not content.strip():
        raise ValueError("OPML file is empty")
    if _RAW_DTD_OR_ENTITY_RE.search(content):
        raise ValueError("OPML XML declarations with DOCTYPE or ENTITY are not allowed")

    text: str
    try:
        if content.startswith(b"\xef\xbb\xbf"):
            text = content.decode("utf-8-sig", errors="strict")
        elif content.startswith((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff")):
            text = content.decode("utf-32", errors="strict")
        elif content.startswith((b"\xff\xfe", b"\xfe\xff")):
            text = content.decode("utf-16", errors="strict")
        else:
            try:
                text = content.decode("utf-8", errors="strict")
            except UnicodeDecodeError as exc:
                match = _XML_DECL_ENCODING_RE.match(content[:256])
                declared = (
                    match.group(1).decode("ascii", errors="ignore").lower()
                    if match
                    else ""
                )
                codec = _SINGLE_BYTE_ENCODINGS.get(declared)
                if not codec:
                    raise ValueError("OPML file must be UTF-8 encoded XML") from exc
                text = content.decode(codec, errors="strict")
    except UnicodeDecodeError as exc:
        raise ValueError("OPML file must be valid UTF-8 XML") from exc

    if "\x00" in text:
        raise ValueError("Malformed OPML XML")
    if not text.strip():
        raise ValueError("OPML file is empty")
    if _TEXT_DTD_OR_ENTITY_RE.search(text):
        raise ValueError("OPML XML declarations with DOCTYPE or ENTITY are not allowed")

    return _VALID_XML_PROLOG_ENCODING_RE.sub(r"\g<1>UTF-8\g<2>", text, count=1)


def parse_opml_outlines(content: bytes) -> list[dict[str, str]]:
    """Extract feed URLs and titles from flat or nested OPML 1.0 and 2.0 outlines."""

    text = _decode_opml_xml(content)
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise ValueError("Malformed OPML XML") from exc

    if _local_tag(root.tag) != "opml":
        raise ValueError("Invalid OPML document")

    body = next((child for child in root if _local_tag(child.tag) == "body"), None)
    if body is None:
        raise ValueError("Invalid OPML document")

    outlines: list[dict[str, str]] = []
    stack = list(reversed(list(body)))
    visited = 0
    while stack:
        elem = stack.pop()
        visited += 1
        if visited > OPML_MAX_OUTLINES * 4:
            raise ValueError("OPML file contains too many elements")

        children = list(elem)
        if _local_tag(elem.tag) == "outline":
            attrs: dict[str, str] = {}
            for key, val in elem.attrib.items():
                lower_key = key.strip().lower()
                if lower_key not in attrs:
                    attrs[lower_key] = val

            title = _clean_outline_title(attrs.get("title")) or _clean_outline_title(
                attrs.get("text")
            )
            has_feed_url_attr = "xmlurl" in attrs or "url" in attrs
            outline_type = attrs.get("type", "").strip().lower()
            has_child_outlines = any(
                _local_tag(child.tag) == "outline" for child in children
            )

            if has_feed_url_attr:
                raw_url = (
                    attrs["xmlurl"] if "xmlurl" in attrs else attrs.get("url", "")
                )
                outlines.append({"url": str(raw_url or "").strip(), "title": title})
                if len(outlines) > OPML_MAX_OUTLINES:
                    raise ValueError("OPML file contains too many outlines")
            elif outline_type in {"rss", "atom", "feed"} and not has_child_outlines:
                outlines.append({"url": "", "title": title})
                if len(outlines) > OPML_MAX_OUTLINES:
                    raise ValueError("OPML file contains too many outlines")

        if children:
            stack.extend(reversed(children))

    if not outlines:
        raise ValueError("No feed URLs found in OPML file")
    return outlines


def _parse_candidate_url(raw_url: str) -> tuple[str, str | None]:
    cleaned = raw_url.strip()
    if not cleaned or len(cleaned) > 2048:
        return cleaned, None
    try:
        normalized = str(_HTTP_URL_ADAPTER.validate_python(cleaned))
        return normalized, normalized
    except ValidationError:
        pass
    try:
        parsed = urlsplit(cleaned)
        if parsed.scheme and parsed.hostname and not parsed.username and not parsed.password:
            scheme = parsed.scheme.lower()
            host = parsed.hostname.lower().rstrip(".")
            default_port = (scheme == "https" and parsed.port == 443) or (
                scheme == "http" and parsed.port == 80
            )
            netloc = (
                host
                if (parsed.port is None or default_port)
                else f"{host}:{parsed.port}"
            )
            path = parsed.path or "/"
            return urlunsplit((scheme, netloc, path, parsed.query, parsed.fragment)), None
    except ValueError:
        pass
    return cleaned, None


def _canonical_url_key(raw_url: str) -> str:
    return _parse_candidate_url(raw_url)[0]


def _public_url_target(raw_url: str) -> tuple[str, str, int]:
    try:
        parsed = urlparse(raw_url)
    except ValueError as exc:
        raise ValueError("Invalid public URL") from exc
    if parsed.scheme != "https":
        raise ValueError("Sources must use HTTPS")
    if (
        not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise ValueError("Invalid public URL")
    try:
        raw_port = parsed.port
    except ValueError as exc:
        raise ValueError("Invalid public URL") from exc
    if raw_port == 0:
        raise ValueError("Invalid public URL")
    host = parsed.hostname.lower().rstrip(".")
    if not host:
        raise ValueError("Invalid public URL")
    if host in security.BLOCKED_HOSTS or host.endswith(".local"):
        raise ValueError("Local addresses are not allowed")
    port = raw_port if raw_port is not None else 443
    return (parsed.scheme, host, port)


def _fallback_hostname_title(normalized_url: str) -> str:
    host = (urlparse(normalized_url).hostname or "").lower().rstrip(".")
    if host.startswith("www.") and len(host) > 4:
        host = host[4:]
    cleaned = _clean_outline_title(host)
    if len(cleaned) >= 2:
        return cleaned
    return "Book feed"


def import_opml_sources(
    content: bytes,
    *,
    lifecycle: Literal["permanent", "one_time"] = "permanent",
    filters: dict[str, Any] | None = None,
    reject_inline_nyt_key: Callable[[str], None] | None = None,
    validate_url: Callable[[str], str] | None = None,
) -> dict[str, Any]:
    """Parse an OPML upload, validate feeds, insert new sources, and queue one sync job."""

    if lifecycle not in {"permanent", "one_time"}:
        raise ValueError("Source lifecycle must be 'permanent' or 'one_time'")

    normalized_filters = normalize_source_filters(filters or {})
    outlines = parse_opml_outlines(content)

    parsed_urls: dict[str, tuple[str, str | None]] = {}

    def parse_url_once(raw_url: str) -> tuple[str, str | None]:
        cached = parsed_urls.get(raw_url)
        if cached is None:
            cached = _parse_candidate_url(raw_url)
            parsed_urls[raw_url] = cached
        return cached

    unique_keys: set[str] = set()
    for item in outlines:
        raw_url = item["url"]
        if not raw_url:
            continue
        key, _ = parse_url_once(raw_url)
        unique_keys.add(key)
        if len(unique_keys) > OPML_MAX_UNIQUE_FEEDS:
            raise ValueError(f"OPML exceeds the {OPML_MAX_UNIQUE_FEEDS}-feed limit")

    existing_urls: set[str] = set()
    for existing in rows("SELECT url FROM sources"):
        stored_url = str(existing["url"] or "").strip()
        if stored_url:
            existing_urls.add(stored_url)
            existing_urls.add(parse_url_once(stored_url)[0])

    url_validator = validate_url or security.validate_public_url
    is_default_public_validator = url_validator is _DEFAULT_VALIDATE_PUBLIC_URL
    seen_in_file: set[str] = set()
    targets_to_validate: dict[tuple[str, str, int] | str, str] = {}
    planned_entries: list[tuple[Any, ...]] = []

    for item in outlines:
        raw_url = item["url"]
        if not raw_url:
            planned_entries.append(("skip", "", "Missing feed URL"))
            continue
        if len(raw_url) > 2048:
            planned_entries.append(("skip", raw_url[:256], "Invalid public URL"))
            continue

        key, normalized_url = parse_url_once(raw_url)
        if key in seen_in_file:
            planned_entries.append(("duplicate",))
            continue
        seen_in_file.add(key)

        if raw_url in existing_urls or key in existing_urls:
            planned_entries.append(("duplicate",))
            continue

        if reject_inline_nyt_key is not None:
            try:
                reject_inline_nyt_key(raw_url)
            except HTTPException as exc:
                planned_entries.append(("skip", raw_url, exc.detail))
                continue
            except ValueError as exc:
                planned_entries.append(("skip", raw_url, exc))
                continue

        target_key: tuple[str, str, int] | str
        if is_default_public_validator:
            try:
                target_key = _public_url_target(raw_url)
            except ValueError as exc:
                planned_entries.append(("skip", raw_url, exc))
                continue
            if normalized_url is None:
                planned_entries.append(("skip", raw_url, "Invalid public URL"))
                continue
        else:
            target_key = key

        targets_to_validate.setdefault(target_key, raw_url)
        planned_entries.append(
            ("candidate", raw_url, normalized_url, item["title"], target_key)
        )

    def check_target(target_url: str) -> ValueError | None:
        try:
            url_validator(target_url)
        except ValueError as exc:
            return exc
        return None

    target_errors: dict[tuple[str, str, int] | str, ValueError | None] = {}
    if len(targets_to_validate) == 1:
        only_key, only_url = next(iter(targets_to_validate.items()))
        target_errors[only_key] = check_target(only_url)
    elif len(targets_to_validate) > 1:
        max_workers = min(max(1, OPML_DNS_CONCURRENCY), len(targets_to_validate))
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = {
                target_key: executor.submit(
                    contextvars.copy_context().run,
                    check_target,
                    target_url,
                )
                for target_key, target_url in targets_to_validate.items()
            }
            first_unexpected: BaseException | None = None
            for target_key, future in futures.items():
                try:
                    target_errors[target_key] = future.result()
                except BaseException as exc:
                    if first_unexpected is None:
                        first_unexpected = exc
            if first_unexpected is not None:
                raise first_unexpected

    to_insert: list[tuple[str, str]] = []
    duplicates = 0
    skipped = 0
    skip_reasons: list[dict[str, str]] = []

    def record_skip(raw_url: str, reason: object) -> None:
        nonlocal skipped
        skipped += 1
        if len(skip_reasons) < OPML_MAX_SKIP_REASONS:
            skip_reasons.append(
                {
                    "url": redact_url(raw_url)[:200] if raw_url else "",
                    "reason": safe_error_message(reason, limit=160),
                }
            )

    for entry in planned_entries:
        kind = entry[0]
        if kind == "duplicate":
            duplicates += 1
            continue
        if kind == "skip":
            _, skip_url, reason = entry
            record_skip(skip_url, reason)
            continue

        _, raw_url, normalized_url, title, target_key = entry
        target_error = target_errors.get(target_key)
        if target_error is not None:
            record_skip(raw_url, target_error)
            continue

        if normalized_url is None:
            record_skip(raw_url, "Invalid public URL")
            continue

        if normalized_url in existing_urls:
            duplicates += 1
            continue

        name = (
            title[:100].strip()
            if len(title) >= 2
            else _fallback_hostname_title(normalized_url)
        )
        if len(name) < 2:
            name = _fallback_hostname_title(normalized_url)

        to_insert.append((name, normalized_url))
        existing_urls.add(normalized_url)

    source_ids: list[int] = []
    if to_insert:
        filters_json = json.dumps(normalized_filters)
        with transaction() as con:
            for name, normalized_url in to_insert:
                try:
                    cursor = con.execute(
                        "INSERT INTO sources(name,url,enabled,weight,lifecycle,filters) "
                        "VALUES(?,?,1,1.0,?,?)",
                        (name, normalized_url, lifecycle, filters_json),
                    )
                    if cursor.lastrowid is not None:
                        source_ids.append(int(cursor.lastrowid))
                except sqlite3.IntegrityError:
                    duplicates += 1

    imported = len(source_ids)
    job_id = enqueue_job("sync", dedupe=True) if imported > 0 else None
    return {
        "imported": imported,
        "duplicates": duplicates,
        "skipped": skipped,
        "skip_reasons": skip_reasons,
        "source_ids": source_ids,
        "lifecycle": lifecycle,
        "filters": normalized_filters,
        "job_id": job_id,
    }


def _is_exportable_custom_source(source: dict[str, Any]) -> bool:
    return bool(
        source.get("kind") == "web"
        and not source.get("is_default")
        and source.get("url") not in DEFAULT_SOURCE_URLS
        and source.get("enabled")
    )


def export_sources_opml() -> bytes:
    """Serialize enabled custom sources in the active profile as OPML 2.0 UTF-8 XML."""

    custom_sources = [
        source
        for source in rows("SELECT * FROM sources ORDER BY name COLLATE NOCASE, id")
        if _is_exportable_custom_source(source)
    ]

    opml_el = ET.Element("opml", {"version": "2.0"})
    head_el = ET.SubElement(opml_el, "head")
    title_el = ET.SubElement(head_el, "title")
    title_el.text = "Bookward Sources"
    created_el = ET.SubElement(head_el, "dateCreated")
    created_el.text = format_datetime(datetime.now(UTC), usegmt=True)

    body_el = ET.SubElement(opml_el, "body")
    for source in custom_sources:
        name = _sanitize_xml_text(source["name"]).strip() or _fallback_hostname_title(
            str(source["url"])
        )
        url = _sanitize_xml_text(source["url"]).strip()
        ET.SubElement(
            body_el,
            "outline",
            {
                "text": name,
                "title": name,
                "type": "rss",
                "xmlUrl": url,
            },
        )

    ET.indent(opml_el, space="  ")
    serialized = ET.tostring(opml_el, encoding="unicode", xml_declaration=False)
    return f'<?xml version="1.0" encoding="UTF-8"?>\n{serialized}\n'.encode("utf-8")
