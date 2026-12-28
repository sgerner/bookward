"""Google Books associated-volume preview provider.

Google API terms prohibit creating a permanent database of API content or
keeping cached copies longer than the response permits.  This adapter therefore
uses a bounded process-memory cache only when the response explicitly grants a
public ``max-age`` and is intended for preview/shadow calls.  It never writes
Google volume metadata or raw responses to SQLite.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import json
import re
import time
from typing import Any
from urllib.parse import quote, urlencode

import httpx

from ..associations import Association, RateLimiter, select_seed_reads
from .. import google_books_access
from ..config import settings
from ..identity import ReadIdentityIndex
from ..isbn import isbn_parts, normalize_isbn_identifier
from .common import (
    AssociationRunCircuitBreaker,
    DEFAULT_USER_AGENT,
    clean as _clean,
    fetch_pinned_association_json,
    title_key as _title_key,
)


GOOGLE_BOOKS_PROVIDER = "google_books_associated"
GOOGLE_BOOKS_BASE = "https://www.googleapis.com"
GOOGLE_BOOKS_PATH = "/books/v1"
GOOGLE_BOOKS_USER_AGENT = DEFAULT_USER_AGENT


def _authors(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    return [_clean(item, 300) for item in value if _clean(item, 300)]


def _volume_isbn(volume_info: Mapping[str, Any]) -> str:
    identifiers = volume_info.get("industryIdentifiers")
    if not isinstance(identifiers, list):
        return ""
    values = [
        entry.get("identifier")
        for entry in identifiers
        if isinstance(entry, Mapping)
        and str(entry.get("type") or "").upper() in {"ISBN_10", "ISBN_13"}
        and entry.get("identifier")
    ]
    isbn13, isbn10 = isbn_parts(values)
    return isbn13 or isbn10


@dataclass(slots=True)
class _MemoryCacheEntry:
    expires_at: float
    payload: Any


class GoogleMemoryCache:
    """Bounded, process-local cache used only when Google permits caching."""

    def __init__(self, *, max_entries: int = 64, clock=time.monotonic):
        self.max_entries = max(1, int(max_entries))
        self.clock = clock
        self._entries: dict[str, _MemoryCacheEntry] = {}

    def get(self, key: str) -> Any | None:
        entry = self._entries.get(key)
        if entry is None:
            return None
        if entry.expires_at <= self.clock():
            self._entries.pop(key, None)
            return None
        return entry.payload

    def put(self, key: str, payload: Any, ttl_seconds: float) -> None:
        if ttl_seconds <= 0:
            return
        self._entries[key] = _MemoryCacheEntry(self.clock() + ttl_seconds, payload)
        while len(self._entries) > self.max_entries:
            oldest = min(self._entries, key=lambda item: self._entries[item].expires_at)
            self._entries.pop(oldest, None)

    def __len__(self) -> int:
        return len(self._entries)


def _cache_ttl(headers: Mapping[str, str]) -> float:
    value = str(headers.get("cache-control", "")).casefold()
    if any(token in value for token in ("no-store", "no-cache", "private")):
        return 0.0
    match = re.search(r"(?:^|,)\s*max-age\s*=\s*(\d+)", value)
    return float(match.group(1)) if match else 0.0


class GoogleBooksClient:
    def __init__(
        self,
        api_key: str = "",
        *,
        cache: GoogleMemoryCache | None = None,
        rate_limiter: RateLimiter | None = None,
        timeout_seconds: float | None = None,
        max_cache_ttl_seconds: float = 3600,
    ):
        self.api_key = str(api_key or "").strip()
        self.cache = cache or GoogleMemoryCache()
        self.rate_limiter = rate_limiter or RateLimiter(0.2)
        self.timeout_seconds = timeout_seconds or min(settings.source_timeout_seconds, 15.0)
        self.max_cache_ttl_seconds = max(1.0, float(max_cache_ttl_seconds))

    def _cache_key(self, path: str, params: Mapping[str, Any]) -> str:
        return f"{path}?{urlencode(sorted((str(key), str(value)) for key, value in params.items()))}"

    async def get_json(self, path: str, params: Mapping[str, Any] | None = None) -> Any:
        if not path.startswith("/") or "//" in path:
            raise ValueError("Google Books path must be relative")
        query = dict(params or {})
        if not google_books_access.available(self.api_key):
            return {}
        query["key"] = self.api_key
        cache_key = self._cache_key(path, {key: value for key, value in query.items() if key != "key"})
        cached = self.cache.get(cache_key)
        if cached is not None:
            return cached
        await self.rate_limiter.wait()
        ttl = 0.0

        def _capture_ttl(response: httpx.Response) -> None:
            nonlocal ttl
            ttl = min(_cache_ttl(response.headers), self.max_cache_ttl_seconds)

        try:
            payload, _ = await fetch_pinned_association_json(
                httpx.URL(GOOGLE_BOOKS_BASE).join(path),
                provider=GOOGLE_BOOKS_PROVIDER,
                request_key=cache_key,
                source_label="Google Books",
                params=query,
                timeout_seconds=self.timeout_seconds,
                max_bytes=settings.source_max_bytes,
                user_agent=GOOGLE_BOOKS_USER_AGENT,
                require_mapping=True,
                on_response=_capture_ttl,
            )
        except httpx.HTTPStatusError as exc:
            if google_books_access.note_quota_response(self.api_key, exc.response):
                return {}
            raise
        if ttl > 0:
            self.cache.put(cache_key, dict(payload), ttl)
        return dict(payload)


class GoogleBooksAssociatedProvider:
    provider = GOOGLE_BOOKS_PROVIDER

    def __init__(
        self,
        api_key: str = "",
        *,
        client: GoogleBooksClient | None = None,
        max_seeds: int = 5,
        max_items_per_seed: int = 25,
        max_consecutive_failures: int = 3,
        max_run_seconds: float | None = None,
    ):
        self.client = client or GoogleBooksClient(api_key)
        self.max_seeds = max(1, int(max_seeds))
        self.max_items_per_seed = max(1, int(max_items_per_seed))
        self.max_consecutive_failures = max(1, int(max_consecutive_failures))
        self.max_run_seconds = (
            max(0.0, float(max_run_seconds)) if max_run_seconds is not None else None
        )

    async def _find_volume(self, read: Mapping[str, Any]) -> str | None:
        isbn = normalize_isbn_identifier(read.get("isbn"))
        query = f"isbn:{isbn}" if isbn else f"intitle:{read.get('title', '')} inauthor:{read.get('author', '')}"
        payload = await self.client.get_json(
            f"{GOOGLE_BOOKS_PATH}/volumes",
            {"q": query[:500], "maxResults": 5, "projection": "lite"},
        )
        wanted_title = _title_key(read.get("title"))
        wanted_author = _title_key(read.get("author"))
        for item in payload.get("items", []) if isinstance(payload, Mapping) else []:
            if not isinstance(item, Mapping):
                continue
            info = item.get("volumeInfo") if isinstance(item.get("volumeInfo"), Mapping) else {}
            title = _title_key(info.get("title"))
            authors = _authors(info.get("authors"))
            author_match = any(_title_key(author) == wanted_author for author in authors)
            volume_id = _clean(item.get("id"), 200)
            if volume_id and title == wanted_title and (author_match or isbn):
                return volume_id
        return None

    def select_seeds(self, reads: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
        return select_seed_reads(reads, max_seeds=self.max_seeds, max_per_author=2)

    async def collect(self, reads: Sequence[Mapping[str, Any]]) -> list[Association]:
        seeds = await asyncio.to_thread(self.select_seeds, reads)
        read_identity_index = await asyncio.to_thread(ReadIdentityIndex.from_reads, reads)
        output: list[Association] = []
        seen: set[tuple[int, str]] = set()
        breaker = AssociationRunCircuitBreaker(
            max_consecutive_failures=self.max_consecutive_failures,
            max_run_seconds=self.max_run_seconds,
        )
        for seed in seeds:
            if breaker.should_stop():
                break
            try:
                volume_id = await self._find_volume(seed)
                if not volume_id:
                    breaker.record_success()
                    continue
                payload = await self.client.get_json(
                    f"{GOOGLE_BOOKS_PATH}/volumes/{quote(volume_id, safe='')}/associated",
                    {"association": "end-of-volume", "maxAllowedMaturityRating": "not-mature"},
                )
            except (httpx.HTTPError, ValueError, json.JSONDecodeError) as exc:
                if breaker.record_failure(exc):
                    break
                continue
            breaker.record_success()
            for rank, item in enumerate(
                payload.get("items", []) if isinstance(payload, Mapping) else [], start=1
            ):
                if rank > self.max_items_per_seed or not isinstance(item, Mapping):
                    break
                info = item.get("volumeInfo") if isinstance(item.get("volumeInfo"), Mapping) else {}
                title = _clean(info.get("title"), 500)
                authors = _authors(info.get("authors"))
                author = authors[0] if authors else ""
                external_id = _clean(item.get("id"), 200)
                if not title or not author or not external_id:
                    continue
                candidate_isbn = _volume_isbn(info)
                candidate_identity = {
                    "title": title,
                    "author": author,
                    "work_id": external_id,
                    "work_id_provider": "google_books",
                    "isbn": candidate_isbn,
                }
                if read_identity_index.matches(candidate_identity):
                    continue
                key = (int(seed["id"]), external_id)
                if key in seen:
                    continue
                seen.add(key)
                source_url = _clean(
                    info.get("canonicalVolumeLink") or info.get("infoLink"),
                    1000,
                ) or f"https://books.google.com/books?id={quote(external_id, safe='')}"
                output.append(
                    Association(
                        provider=self.provider,
                        seed_read_id=int(seed["id"]),
                        external_id=external_id,
                        title=title,
                        author=author,
                        source_url=source_url,
                        isbn=candidate_isbn,
                        rank=rank,
                        metadata={
                            "seed_volume_id": volume_id,
                            "explanation": _clean(
                                (item.get("recommendedInfo") or {}).get("explanation")
                                if isinstance(item.get("recommendedInfo"), Mapping)
                                else "",
                                1000,
                            ),
                        },
                    )
                )
        breaker.raise_if_total_failure()
        return output
