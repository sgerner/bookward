"""OPML 1.0/2.0 subscription import, validation, batch registration, and export."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from concurrent.futures import (
    FIRST_COMPLETED,
    Future,
    ThreadPoolExecutor,
    wait as wait_futures,
)
from contextlib import contextmanager
import contextvars
from datetime import UTC, datetime
from email.utils import format_datetime
import json
import re
import sqlite3
import threading
import time
from typing import Any, Literal
from urllib.parse import urlparse, urlsplit, urlunsplit
import xml.etree.ElementTree as ET

from fastapi import HTTPException
from pydantic import HttpUrl, TypeAdapter, ValidationError

from .database import DEFAULT_SOURCE_URLS, rows, transaction
from .ingestion import normalize_source_filters
from .rebuild_scheduling import enqueue_followup_job
from .quality import reconcile_reenabled_sources
from .security import PublicTarget, redact_url, safe_error_message
from . import security

OPML_MAX_BYTES = 2_000_000
OPML_MAX_UNIQUE_FEEDS = 250
OPML_MAX_SKIP_REASONS = 25
OPML_MAX_OUTLINES = 5_000
OPML_DNS_CONCURRENCY = 16
OPML_DNS_HOST_TIMEOUT_SECONDS = 5.0
OPML_DNS_TOTAL_TIMEOUT_SECONDS = 15.0
OPML_DNS_PER_IMPORT_CONCURRENCY = 8
_OPML_DNS_TIMEOUT_ERROR = "Host resolution timed out"
OPML_FILENAME = "bookward-sources.opml"
BOOKWARD_OPML_NAMESPACE = "https://bookward.app/ns/opml/1.0"
ET.register_namespace("bookward", BOOKWARD_OPML_NAMESPACE)

_HTTP_URL_ADAPTER = TypeAdapter(HttpUrl)
_DEFAULT_VALIDATE_PUBLIC_URL = security.validate_public_url
_DEFAULT_RESOLVE_PUBLIC_TARGET = security.resolve_public_target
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


def _bookward_attr(name: str) -> str:
    return f"{{{BOOKWARD_OPML_NAMESPACE}}}{name}"


def _parse_bookward_bool(raw: object) -> bool | None:
    cleaned = str(raw or "").strip().lower()
    if cleaned in {"true", "1", "yes"}:
        return True
    if cleaned in {"false", "0", "no"}:
        return False
    return None


def _parse_bookward_genres(raw: object) -> list[str]:
    text = str(raw or "")
    return [part.strip() for part in text.split(",") if part.strip()]


def _extract_bookward_metadata(attrib: Mapping[str, str]) -> dict[str, Any]:
    metadata: dict[str, Any] = {}
    for key, val in attrib.items():
        if not key.startswith("{") or "}" not in key:
            continue
        namespace, local = key[1:].split("}", 1)
        if (
            namespace != BOOKWARD_OPML_NAMESPACE
            and not namespace.lower().startswith("https://bookward.app/ns/opml")
        ):
            continue
        local_key = local.strip().lower()
        if local_key == "lifecycle":
            cleaned = str(val or "").strip().lower()
            if cleaned in {"permanent", "one_time"}:
                metadata["lifecycle"] = cleaned
        elif local_key == "enabled":
            parsed_bool = _parse_bookward_bool(val)
            if parsed_bool is not None:
                metadata["enabled"] = parsed_bool
        elif local_key in {"includegenres", "include_genres"}:
            metadata["include_genres"] = _parse_bookward_genres(val)
        elif local_key in {"excludegenres", "exclude_genres"}:
            metadata["exclude_genres"] = _parse_bookward_genres(val)
    return metadata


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


def parse_opml_outlines(content: bytes) -> list[dict[str, Any]]:
    """Extract feed URLs, titles, and optional Bookward metadata from OPML 1.0/2.0 outlines."""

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

    outlines: list[dict[str, Any]] = []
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
            bookward_meta = _extract_bookward_metadata(elem.attrib)
            has_feed_url_attr = "xmlurl" in attrs or "url" in attrs
            outline_type = attrs.get("type", "").strip().lower()
            has_child_outlines = any(
                _local_tag(child.tag) == "outline" for child in children
            )

            if has_feed_url_attr:
                raw_url = (
                    attrs["xmlurl"] if "xmlurl" in attrs else attrs.get("url", "")
                )
                entry: dict[str, Any] = {"url": str(raw_url or "").strip(), "title": title}
                if bookward_meta:
                    entry["bookward"] = bookward_meta
                outlines.append(entry)
                if len(outlines) > OPML_MAX_OUTLINES:
                    raise ValueError("OPML file contains too many outlines")
            elif outline_type in {"rss", "atom", "feed"} and not has_child_outlines:
                entry = {"url": "", "title": title}
                if bookward_meta:
                    entry["bookward"] = bookward_meta
                outlines.append(entry)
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


class _ResolverPool:
    """Process-wide bounded DNS/URL resolver pool shared across concurrent OPML imports."""

    def __init__(
        self,
        concurrency: int,
        executor_factory: Callable[..., ThreadPoolExecutor],
    ) -> None:
        self.concurrency = concurrency
        self._executor_factory = executor_factory
        self.semaphore = threading.BoundedSemaphore(concurrency)
        self._executor: ThreadPoolExecutor | None = None
        self._executor_lock = threading.Lock()
        self.inflight_lock = threading.Lock()
        self.inflight: dict[PublicTarget, Future[str | None]] = {}
        self._inflight_waiters: dict[Future[str | None], int] = {}

    @contextmanager
    def slot(self, timeout: float | None = None) -> Iterator[None]:
        acquired = (
            self.semaphore.acquire()
            if timeout is None
            else self.semaphore.acquire(timeout=max(0.0, timeout))
        )
        if not acquired:
            raise TimeoutError("Timed out waiting for OPML DNS resolver slot")
        try:
            yield
        finally:
            self.semaphore.release()

    def acquire_existing_inflight(
        self, target: PublicTarget
    ) -> Future[str | None] | None:
        with self.inflight_lock:
            existing = self.inflight.get(target)
            if existing is not None:
                self._inflight_waiters[existing] = (
                    self._inflight_waiters.get(existing, 0) + 1
                )
            return existing

    def submit_or_join_inflight(
        self,
        target: PublicTarget,
        executor: ThreadPoolExecutor,
        runner: Callable[[_ResolverPool, PublicTarget], str | None],
    ) -> tuple[Future[str | None], bool]:
        created = False
        with self.inflight_lock:
            existing = self.inflight.get(target)
            if existing is None:
                existing = executor.submit(
                    contextvars.copy_context().run,
                    runner,
                    self,
                    target,
                )
                self.inflight[target] = existing
                self._inflight_waiters[existing] = 1
                created = True
            else:
                self._inflight_waiters[existing] = (
                    self._inflight_waiters.get(existing, 0) + 1
                )
        if created:
            def _cleanup_inflight(done_future: Future[str | None]) -> None:
                with self.inflight_lock:
                    if self.inflight.get(target) is done_future:
                        self.inflight.pop(target, None)

            existing.add_done_callback(_cleanup_inflight)
        return existing, created

    def release_inflight_waiter(self, future: Future[str | None]) -> bool:
        with self.inflight_lock:
            remaining = self._inflight_waiters.get(future, 0) - 1
            if remaining <= 0:
                self._inflight_waiters.pop(future, None)
                return True
            self._inflight_waiters[future] = remaining
            return False

    def executor(self) -> ThreadPoolExecutor:
        if self._executor is None:
            with self._executor_lock:
                if self._executor is None:
                    self._executor = self._executor_factory(
                        max_workers=self.concurrency,
                        thread_name_prefix="bookward-opml-dns",
                    )
        return self._executor

    def shutdown(self, *, wait: bool = False) -> None:
        with self._executor_lock:
            executor = self._executor
            self._executor = None
        if executor is not None:
            executor.shutdown(wait=wait)


_RESOLVER_POOL_LOCK = threading.Lock()
_RESOLVER_POOL: _ResolverPool | None = None


def _resolver_pool() -> _ResolverPool:
    global _RESOLVER_POOL
    desired = max(1, int(OPML_DNS_CONCURRENCY))
    factory = ThreadPoolExecutor
    pool = _RESOLVER_POOL
    if (
        pool is not None
        and pool.concurrency == desired
        and pool._executor_factory is factory
    ):
        return pool
    stale_pool: _ResolverPool | None = None
    with _RESOLVER_POOL_LOCK:
        pool = _RESOLVER_POOL
        if (
            pool is None
            or pool.concurrency != desired
            or pool._executor_factory is not factory
        ):
            stale_pool = pool
            pool = _ResolverPool(desired, factory)
            _RESOLVER_POOL = pool
    if stale_pool is not None:
        stale_pool.shutdown(wait=False)
    return pool


def shutdown_opml_resolver(*, wait: bool = False) -> None:
    """Shut down the shared OPML DNS executor if one was created."""

    global _RESOLVER_POOL
    with _RESOLVER_POOL_LOCK:
        pool = _RESOLVER_POOL
        _RESOLVER_POOL = None
    if pool is not None:
        pool.shutdown(wait=wait)


def _check_public_target(target: PublicTarget) -> str | None:
    try:
        security.resolve_public_target_address(target)
    except ValueError as exc:
        return str(exc)
    return None


def _run_inflight_public_target(
    pool: _ResolverPool, target: PublicTarget
) -> str | None:
    try:
        with pool.slot():
            return _check_public_target(target)
    finally:
        with pool.inflight_lock:
            pool.inflight.pop(target, None)


def _resolve_public_targets(
    pool: _ResolverPool, targets: Sequence[PublicTarget]
) -> dict[PublicTarget, str | None]:
    if not targets:
        return {}

    pending = list(dict.fromkeys(targets))
    per_import_limit = max(
        1, min(int(OPML_DNS_PER_IMPORT_CONCURRENCY), pool.concurrency)
    )
    host_timeout = max(0.0, float(OPML_DNS_HOST_TIMEOUT_SECONDS))
    total_timeout = max(0.0, float(OPML_DNS_TOTAL_TIMEOUT_SECONDS))
    total_deadline = time.monotonic() + total_timeout

    errors: dict[PublicTarget, str | None] = {}
    first_unexpected: BaseException | None = None
    active: dict[Future[str | None], tuple[PublicTarget, float, bool]] = {}
    stalled_owned: set[Future[str | None]] = set()
    tracked_waiters: set[Future[str | None]] = set()

    def owned_count() -> int:
        done_stalled = [fut for fut in stalled_owned if fut.done()]
        for fut in done_stalled:
            stalled_owned.discard(fut)
        return len(stalled_owned) + sum(
            1 for _, _, owns_slot in active.values() if owns_slot
        )

    def release_waiter(fut: Future[str | None], *, allow_cancel: bool) -> None:
        if fut not in tracked_waiters:
            return
        tracked_waiters.discard(fut)
        should_cancel = pool.release_inflight_waiter(fut)
        if allow_cancel and should_cancel:
            fut.cancel()

    executor: ThreadPoolExecutor | None = None
    pending_idx = 0

    try:
        while pending_idx < len(pending) or active:
            now = time.monotonic()
            if now >= total_deadline:
                for fut, (target, _, _) in list(active.items()):
                    if fut.done():
                        try:
                            errors[target] = fut.result()
                        except BaseException as exc:
                            if first_unexpected is None:
                                first_unexpected = exc
                        release_waiter(fut, allow_cancel=False)
                    else:
                        errors[target] = _OPML_DNS_TIMEOUT_ERROR
                        release_waiter(fut, allow_cancel=True)
                active.clear()
                for target in pending[pending_idx:]:
                    errors[target] = _OPML_DNS_TIMEOUT_ERROR
                break

            while pending_idx < len(pending):
                target = pending[pending_idx]
                existing = pool.acquire_existing_inflight(target)
                if existing is not None:
                    tracked_waiters.add(existing)
                    target_deadline = min(now + host_timeout, total_deadline)
                    active[existing] = (target, target_deadline, False)
                    pending_idx += 1
                    continue

                if owned_count() >= per_import_limit:
                    break

                if executor is None:
                    executor = pool.executor()
                fut, owns_slot = pool.submit_or_join_inflight(
                    target,
                    executor,
                    _run_inflight_public_target,
                )
                tracked_waiters.add(fut)
                target_deadline = min(now + host_timeout, total_deadline)
                active[fut] = (target, target_deadline, owns_slot)
                pending_idx += 1

            now = time.monotonic()
            next_deadline = total_deadline
            for _, target_deadline, _ in active.values():
                if target_deadline < next_deadline:
                    next_deadline = target_deadline

            wait_set: set[Future[str | None]] = set(active.keys())
            if pending_idx < len(pending) and stalled_owned:
                wait_set.update(stalled_owned)
            if not wait_set:
                break

            done, _ = wait_futures(
                wait_set,
                timeout=max(0.0, next_deadline - now),
                return_when=FIRST_COMPLETED,
            )

            for fut in done:
                if fut in stalled_owned:
                    stalled_owned.discard(fut)
                info = active.pop(fut, None)
                if info is not None:
                    target, _, _ = info
                    try:
                        errors[target] = fut.result()
                    except BaseException as exc:
                        if first_unexpected is None:
                            first_unexpected = exc
                    release_waiter(fut, allow_cancel=False)

            now = time.monotonic()
            for fut, (target, target_deadline, owns_slot) in list(active.items()):
                if fut.done():
                    active.pop(fut, None)
                    try:
                        errors[target] = fut.result()
                    except BaseException as exc:
                        if first_unexpected is None:
                            first_unexpected = exc
                    release_waiter(fut, allow_cancel=False)
                elif now >= target_deadline:
                    active.pop(fut, None)
                    errors[target] = _OPML_DNS_TIMEOUT_ERROR
                    release_waiter(fut, allow_cancel=True)
                    if owns_slot and not fut.done():
                        stalled_owned.add(fut)
    finally:
        for fut in list(tracked_waiters):
            release_waiter(fut, allow_cancel=True)

    if first_unexpected is not None:
        raise first_unexpected
    return errors


def _resolve_custom_targets(
    pool: _ResolverPool,
    targets: Mapping[str, str],
    url_validator: Callable[[str], str],
) -> dict[str, str | None]:
    if not targets:
        return {}

    pending = list(targets.items())
    per_import_limit = max(
        1, min(int(OPML_DNS_PER_IMPORT_CONCURRENCY), pool.concurrency)
    )
    host_timeout = max(0.0, float(OPML_DNS_HOST_TIMEOUT_SECONDS))
    total_timeout = max(0.0, float(OPML_DNS_TOTAL_TIMEOUT_SECONDS))
    total_deadline = time.monotonic() + total_timeout

    def check_url(target_url: str, target_deadline: float) -> str | None:
        remaining = target_deadline - time.monotonic()
        if remaining <= 0.0:
            return _OPML_DNS_TIMEOUT_ERROR
        try:
            with pool.slot(timeout=remaining):
                try:
                    url_validator(target_url)
                except ValueError as exc:
                    return str(exc)
                return None
        except TimeoutError:
            return _OPML_DNS_TIMEOUT_ERROR

    executor = pool.executor()
    errors: dict[str, str | None] = {}
    first_unexpected: BaseException | None = None
    active: dict[Future[str | None], tuple[str, float]] = {}
    stalled_owned: set[Future[str | None]] = set()
    pending_idx = 0

    def owned_count() -> int:
        done_stalled = [fut for fut in stalled_owned if fut.done()]
        for fut in done_stalled:
            stalled_owned.discard(fut)
        return len(stalled_owned) + len(active)

    try:
        while pending_idx < len(pending) or active:
            now = time.monotonic()
            if now >= total_deadline:
                for fut, (target_key, _) in list(active.items()):
                    if fut.done():
                        try:
                            errors[target_key] = fut.result()
                        except BaseException as exc:
                            if first_unexpected is None:
                                first_unexpected = exc
                    else:
                        errors[target_key] = _OPML_DNS_TIMEOUT_ERROR
                        fut.cancel()
                active.clear()
                for target_key, _ in pending[pending_idx:]:
                    errors[target_key] = _OPML_DNS_TIMEOUT_ERROR
                break

            while pending_idx < len(pending) and owned_count() < per_import_limit:
                target_key, target_url = pending[pending_idx]
                target_deadline = min(now + host_timeout, total_deadline)
                fut = executor.submit(
                    contextvars.copy_context().run,
                    check_url,
                    target_url,
                    target_deadline,
                )
                active[fut] = (target_key, target_deadline)
                pending_idx += 1

            now = time.monotonic()
            next_deadline = total_deadline
            for _, target_deadline in active.values():
                if target_deadline < next_deadline:
                    next_deadline = target_deadline

            wait_set: set[Future[str | None]] = set(active.keys())
            if pending_idx < len(pending) and stalled_owned:
                wait_set.update(stalled_owned)
            if not wait_set:
                break

            done, _ = wait_futures(
                wait_set,
                timeout=max(0.0, next_deadline - now),
                return_when=FIRST_COMPLETED,
            )

            for fut in done:
                if fut in stalled_owned:
                    stalled_owned.discard(fut)
                info = active.pop(fut, None)
                if info is not None:
                    target_key, _ = info
                    try:
                        errors[target_key] = fut.result()
                    except BaseException as exc:
                        if first_unexpected is None:
                            first_unexpected = exc

            now = time.monotonic()
            for fut, (target_key, target_deadline) in list(active.items()):
                if fut.done():
                    active.pop(fut, None)
                    try:
                        errors[target_key] = fut.result()
                    except BaseException as exc:
                        if first_unexpected is None:
                            first_unexpected = exc
                elif now >= target_deadline:
                    active.pop(fut, None)
                    errors[target_key] = _OPML_DNS_TIMEOUT_ERROR
                    fut.cancel()
                    if not fut.done():
                        stalled_owned.add(fut)
    finally:
        for fut in active:
            fut.cancel()

    if first_unexpected is not None:
        raise first_unexpected
    return errors


def _fallback_hostname_title(normalized_url: str) -> str:
    host = (urlparse(normalized_url).hostname or "").lower().rstrip(".")
    if host.startswith("www.") and len(host) > 4:
        host = host[4:]
    cleaned = _clean_outline_title(host)
    if len(cleaned) >= 2:
        return cleaned
    return "Book feed"


def _is_paused_custom_source(source: Mapping[str, Any]) -> bool:
    return bool(
        source.get("kind") == "web"
        and not source.get("is_default")
        and source.get("url") not in DEFAULT_SOURCE_URLS
        and not source.get("enabled")
    )


def _resolve_outline_settings(
    item: Mapping[str, Any],
    *,
    default_lifecycle: Literal["permanent", "one_time"],
    default_filters: dict[str, list[str]],
    override_metadata: bool,
) -> tuple[Literal["permanent", "one_time"], bool, dict[str, list[str]]]:
    if override_metadata:
        return default_lifecycle, True, default_filters
    meta = item.get("bookward")
    if not isinstance(meta, Mapping) or not meta:
        return default_lifecycle, True, default_filters
    raw_lifecycle = meta.get("lifecycle")
    entry_lifecycle: Literal["permanent", "one_time"] = (
        "one_time"
        if raw_lifecycle == "one_time"
        else ("permanent" if raw_lifecycle == "permanent" else default_lifecycle)
    )
    entry_enabled = meta["enabled"] if isinstance(meta.get("enabled"), bool) else True
    include_genres = (
        meta["include_genres"]
        if "include_genres" in meta
        else default_filters["include_genres"]
    )
    exclude_genres = (
        meta["exclude_genres"]
        if "exclude_genres" in meta
        else default_filters["exclude_genres"]
    )
    entry_filters = normalize_source_filters(
        {"include_genres": include_genres, "exclude_genres": exclude_genres}
    )
    return entry_lifecycle, entry_enabled, entry_filters


def import_opml_sources(
    content: bytes,
    *,
    lifecycle: Literal["permanent", "one_time"] = "permanent",
    filters: dict[str, Any] | None = None,
    override_metadata: bool = False,
    reject_inline_nyt_key: Callable[[str], None] | None = None,
    validate_url: Callable[[str], str] | None = None,
) -> dict[str, Any]:
    """Parse an OPML upload, validate feeds, insert or reactivate sources, and queue one sync job."""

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
    paused_custom_by_url: dict[str, dict[str, Any]] = {}
    for existing in rows(
        "SELECT id, name, url, kind, enabled, is_default FROM sources"
    ):
        stored_url = str(existing["url"] or "").strip()
        if not stored_url:
            continue
        canonical_key = parse_url_once(stored_url)[0]
        if _is_paused_custom_source(existing):
            paused_custom_by_url.setdefault(stored_url, existing)
            paused_custom_by_url.setdefault(canonical_key, existing)
        else:
            existing_urls.add(stored_url)
            existing_urls.add(canonical_key)

    url_validator = validate_url or security.validate_public_url
    is_default_public_validator = (
        url_validator is _DEFAULT_VALIDATE_PUBLIC_URL
        and security.resolve_public_target is _DEFAULT_RESOLVE_PUBLIC_TARGET
    )
    seen_in_file: set[str] = set()
    public_targets: list[PublicTarget] = []
    seen_public_targets: set[PublicTarget] = set()
    custom_targets: dict[str, str] = {}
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

        entry_settings = _resolve_outline_settings(
            item,
            default_lifecycle=lifecycle,
            default_filters=normalized_filters,
            override_metadata=override_metadata,
        )

        if is_default_public_validator:
            try:
                public_target = security.parse_public_target(raw_url)
            except ValueError as exc:
                planned_entries.append(("skip", raw_url, exc))
                continue
            if normalized_url is None:
                planned_entries.append(("skip", raw_url, "Invalid public URL"))
                continue
            if public_target not in seen_public_targets:
                seen_public_targets.add(public_target)
                public_targets.append(public_target)
            planned_entries.append(
                (
                    "candidate_public",
                    raw_url,
                    normalized_url,
                    item["title"],
                    public_target,
                    entry_settings,
                )
            )
        else:
            custom_targets.setdefault(key, raw_url)
            planned_entries.append(
                (
                    "candidate_custom",
                    raw_url,
                    normalized_url,
                    item["title"],
                    key,
                    entry_settings,
                )
            )

    pool = _resolver_pool()
    public_target_errors = (
        _resolve_public_targets(pool, public_targets)
        if is_default_public_validator
        else {}
    )
    custom_target_errors = (
        {}
        if is_default_public_validator
        else _resolve_custom_targets(pool, custom_targets, url_validator)
    )

    to_insert: list[tuple[str, str, bool, Literal["permanent", "one_time"], str]] = []
    to_reactivate: list[tuple[int, str, str, Literal["permanent", "one_time"], str]] = []
    planned_reactivate_ids: set[int] = set()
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

        _, raw_url, normalized_url, title, target_key, entry_settings = entry
        entry_lifecycle, entry_enabled, entry_filters = entry_settings
        target_error = (
            public_target_errors.get(target_key)
            if kind == "candidate_public"
            else custom_target_errors.get(target_key)
        )
        if target_error is not None:
            record_skip(raw_url, target_error)
            continue

        if normalized_url is None:
            record_skip(raw_url, "Invalid public URL")
            continue

        if normalized_url in existing_urls:
            duplicates += 1
            continue

        canonical_key = parse_url_once(raw_url)[0]
        paused_source = (
            paused_custom_by_url.get(raw_url)
            or paused_custom_by_url.get(canonical_key)
            or paused_custom_by_url.get(normalized_url)
        )
        if paused_source is not None:
            if not entry_enabled:
                duplicates += 1
                existing_urls.add(normalized_url)
                continue
            paused_id = int(paused_source["id"])
            if paused_id in planned_reactivate_ids:
                duplicates += 1
                continue
            existing_name = str(paused_source.get("name") or "").strip()
            reactivated_name = (
                title[:100].strip()
                if len(title) >= 2
                else (
                    existing_name
                    if len(existing_name) >= 2
                    else _fallback_hostname_title(normalized_url)
                )
            )
            if len(reactivated_name) < 2:
                reactivated_name = _fallback_hostname_title(normalized_url)
            planned_reactivate_ids.add(paused_id)
            to_reactivate.append(
                (
                    paused_id,
                    reactivated_name,
                    normalized_url,
                    entry_lifecycle,
                    json.dumps(entry_filters),
                )
            )
            existing_urls.add(normalized_url)
            continue

        name = (
            title[:100].strip()
            if len(title) >= 2
            else _fallback_hostname_title(normalized_url)
        )
        if len(name) < 2:
            name = _fallback_hostname_title(normalized_url)

        to_insert.append(
            (
                name,
                normalized_url,
                entry_enabled,
                entry_lifecycle,
                json.dumps(entry_filters),
            )
        )
        existing_urls.add(normalized_url)

    source_ids: list[int] = []
    active_imported = 0
    imported_paused = 0
    reactivated_source_ids: list[int] = []
    if to_insert or to_reactivate:
        with transaction() as con:
            for (
                name,
                normalized_url,
                entry_enabled,
                entry_lifecycle,
                entry_filters_json,
            ) in to_insert:
                try:
                    cursor = con.execute(
                        "INSERT INTO sources(name,url,enabled,weight,lifecycle,filters) "
                        "VALUES(?,?,?,1.0,?,?)",
                        (
                            name,
                            normalized_url,
                            1 if entry_enabled else 0,
                            entry_lifecycle,
                            entry_filters_json,
                        ),
                    )
                    if cursor.lastrowid is not None:
                        source_ids.append(int(cursor.lastrowid))
                        if entry_enabled:
                            active_imported += 1
                        else:
                            imported_paused += 1
                except sqlite3.IntegrityError:
                    duplicates += 1
            for (
                paused_id,
                reactivated_name,
                normalized_url,
                entry_lifecycle,
                entry_filters_json,
            ) in to_reactivate:
                try:
                    if entry_lifecycle == "one_time":
                        cursor = con.execute(
                            "UPDATE sources SET name=?,url=?,enabled=1,lifecycle=?,filters=?,"
                            "last_scanned_at=NULL,last_attempted_at=NULL "
                            "WHERE id=? AND enabled=0",
                            (
                                reactivated_name,
                                normalized_url,
                                entry_lifecycle,
                                entry_filters_json,
                                paused_id,
                            ),
                        )
                    else:
                        cursor = con.execute(
                            "UPDATE sources SET name=?,url=?,enabled=1,lifecycle=?,filters=? "
                            "WHERE id=? AND enabled=0",
                            (
                                reactivated_name,
                                normalized_url,
                                entry_lifecycle,
                                entry_filters_json,
                                paused_id,
                            ),
                        )
                    if cursor.rowcount > 0:
                        reactivated_source_ids.append(paused_id)
                    else:
                        duplicates += 1
                except sqlite3.IntegrityError:
                    duplicates += 1
            if reactivated_source_ids:
                reconcile_reenabled_sources(con, reactivated_source_ids)

    imported = len(source_ids)
    reactivated = len(reactivated_source_ids)
    job_id = (
        enqueue_followup_job("sync")
        if active_imported > 0 or reactivated > 0
        else None
    )
    return {
        "imported": imported,
        "imported_paused": imported_paused,
        "reactivated": reactivated,
        "duplicates": duplicates,
        "skipped": skipped,
        "skip_reasons": skip_reasons,
        "source_ids": source_ids,
        "reactivated_source_ids": reactivated_source_ids,
        "lifecycle": lifecycle,
        "filters": normalized_filters,
        "job_id": job_id,
    }


def _is_exportable_custom_source(source: dict[str, Any]) -> bool:
    return bool(
        source.get("kind") == "web"
        and not source.get("is_default")
        and source.get("url") not in DEFAULT_SOURCE_URLS
    )


def export_sources_opml() -> bytes:
    """Serialize active and paused custom web sources in the active profile as OPML 2.0 UTF-8 XML."""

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
        source_lifecycle = (
            "one_time" if source.get("lifecycle") == "one_time" else "permanent"
        )
        source_enabled = "true" if source.get("enabled") else "false"
        source_filters = normalize_source_filters(source.get("filters"))
        include_genres = _sanitize_xml_text(
            ", ".join(source_filters["include_genres"])
        ).strip()
        exclude_genres = _sanitize_xml_text(
            ", ".join(source_filters["exclude_genres"])
        ).strip()
        ET.SubElement(
            body_el,
            "outline",
            {
                "text": name,
                "title": name,
                "type": "rss",
                "xmlUrl": url,
                _bookward_attr("lifecycle"): source_lifecycle,
                _bookward_attr("enabled"): source_enabled,
                _bookward_attr("includeGenres"): include_genres,
                _bookward_attr("excludeGenres"): exclude_genres,
            },
        )

    ET.indent(opml_el, space="  ")
    serialized = ET.tostring(opml_el, encoding="unicode", xml_declaration=False)
    return f'<?xml version="1.0" encoding="UTF-8"?>\n{serialized}\n'.encode("utf-8")
