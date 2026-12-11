"""Provider-neutral association evidence and bounded provider orchestration.

Association providers are deliberately separate from the visible recommendation
pool.  A provider can discover a title and leave durable evidence behind while
the provider source remains disabled until an offline evaluation proves that
the evidence improves ranking quality.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
import json
import logging
import re
import time
from typing import Any, Protocol
from urllib.parse import urlsplit
from uuid import uuid4

from .database import (
    _ACTIVE_JOB_CLAIM,
    JobClaimError,
    RestoreEpochError,
    bind_restore_epoch,
    connect,
    database_lock,
    normalize_key,
    profile_restore_generation,
    row,
    transaction,
    upsert_candidate_source,
)
from .identity import book_identity
from .isbn import isbn_parts
from .jobs import active_job_claim, run_fenced_write_stage
from .security import safe_error_message
from .tenancy import ProfileDeletedError


LOGGER = logging.getLogger(__name__)
OPEN_LIBRARY_LISTS_PROVIDER = "openlibrary_lists"
_INTERRUPTED_ASSOCIATION_RUN_ERROR = "Interrupted before completion"

_ASSOCIATION_ERROR_FALLBACK = "The request could not be completed."
_ASSOCIATION_TOKEN_RE = re.compile(r"\bbkw_[A-Za-z0-9_-]+")
_ASSOCIATION_BEARER_RE = re.compile(r"\bBearer\s+\S+", re.IGNORECASE)
_ASSOCIATION_BASIC_RE = re.compile(r"\bBasic\s+\S+", re.IGNORECASE)
_ASSOCIATION_CREDENTIAL_KV_RE = re.compile(
    r"\b(?:api[_-]?key|token|secret|password|authorization)\s*[:=]\s*\S+",
    re.IGNORECASE,
)
_ASSOCIATION_URL_USERINFO_RE = re.compile(r"(https?://)[^\s/@]+@", re.IGNORECASE)
_ASSOCIATION_STACK_TRACE_RE = re.compile(
    r'(?:^|\n)\s*File "[^"]+", line \d+|\n\s+at\s+\S+'
)
_ASSOCIATION_INTERNAL_EXCEPTION_RE = re.compile(
    r"\b(?:sqlite3\.|OperationalError|IntegrityError|DatabaseError|PermissionError|"
    r"FileNotFoundError|IsADirectoryError|KeyError|AttributeError)\b|\[Errno\s+-?\d+\]",
    re.IGNORECASE,
)
_ASSOCIATION_LOCAL_PATH_RE = re.compile(
    r"(?<![:\w])/(?:app|data|etc|home|opt|proc|root|run|srv|tmp|usr|var|Users|Volumes)/\S+"
    r"|(?<![:\w])/\S*\.(?:db|sqlite|sqlite3|py|pyc|ts|js|key|pem|env|crt|log|sock|toml|lock)"
    r"(?:-(?:wal|shm|journal))?\b"
    r"|\b[A-Za-z]:\\[^\s\"']+",
    re.IGNORECASE,
)


def _is_openlibrary_list_url(value: object) -> bool:
    try:
        parsed = urlsplit(str(value or ""))
    except ValueError:
        return False
    host = (parsed.hostname or "").casefold().rstrip(".")
    path = parsed.path.casefold()
    return (
        parsed.scheme in {"http", "https"}
        and host in {"openlibrary.org", "www.openlibrary.org"}
        and path.startswith("/people/")
        and "/lists/" in path
    )


@dataclass(frozen=True, slots=True)
class Association:
    """One provider's relationship between a read seed and a book."""

    provider: str
    seed_read_id: int
    external_id: str
    title: str
    author: str
    source_url: str = ""
    isbn: str = ""
    rank: int | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)
    expires_at: str | None = None


@dataclass(frozen=True, slots=True)
class AssociationRunResult:
    id: str
    provider: str
    status: str
    seeds: int
    edges: int
    persisted: int


class AssociationProvider(Protocol):
    provider: str

    async def collect(
        self, reads: Sequence[Mapping[str, Any]]
    ) -> list[Association]: ...


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _timestamp(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="microseconds")


def _parse_timestamp(value: object) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    return parsed.replace(tzinfo=parsed.tzinfo or UTC).astimezone(UTC)


def select_seed_reads(
    reads: Sequence[Mapping[str, Any]],
    *,
    max_seeds: int = 25,
    max_per_author: int = 2,
) -> list[dict[str, Any]]:
    """Select a small, diverse set of highly rated read seeds.

    Three-star and unrated entries are intentionally excluded.  This method is
    deterministic so a provider run can be reproduced in an offline study.
    """

    if max_seeds < 1 or max_per_author < 1:
        return []
    eligible = []
    for read in reads:
        try:
            rating = float(read.get("rating") or 0)
            read_id = int(read.get("id"))
        except (TypeError, ValueError):
            continue
        if not 4 <= rating <= 5:
            continue
        if not str(read.get("title") or "").strip() or not str(read.get("author") or "").strip():
            continue
        eligible.append((
            -rating,
            str(read.get("read_at") or ""),
            read_id,
            dict(read),
        ))
    eligible.sort(key=lambda item: (item[0], item[1], item[2]))
    selected: list[dict[str, Any]] = []
    seen_works: set[str] = set()
    author_counts: dict[str, int] = {}
    for _rating, _date, _read_id, read in eligible:
        work_key = book_identity(read.get("title", ""), read.get("author", ""))
        author_key = book_identity("", read.get("author", ""))
        if work_key in seen_works or author_counts.get(author_key, 0) >= max_per_author:
            continue
        seen_works.add(work_key)
        author_counts[author_key] = author_counts.get(author_key, 0) + 1
        selected.append(read)
        if len(selected) >= max_seeds:
            break
    return selected


class AssociationCache:
    """Small SQLite-backed JSON cache with expiry and an entry bound."""

    def __init__(self, *, max_entries: int = 512):
        self.max_entries = max(1, int(max_entries))

    def get(self, provider: str, cache_key: str) -> Any | None:
        found = row(
            "SELECT payload,expires_at FROM association_cache WHERE provider=? AND cache_key=?",
            (provider, cache_key),
        )
        if not found:
            return None
        expires = _parse_timestamp(found["expires_at"])
        if expires is None or expires <= _utc_now():
            with transaction() as con:
                con.execute(
                    "DELETE FROM association_cache WHERE provider=? AND cache_key=?",
                    (provider, cache_key),
                )
            return None
        try:
            return json.loads(found["payload"])
        except (TypeError, ValueError):
            with transaction() as con:
                con.execute(
                    "DELETE FROM association_cache WHERE provider=? AND cache_key=?",
                    (provider, cache_key),
                )
            return None

    def put(
        self,
        provider: str,
        cache_key: str,
        payload: Any,
        *,
        ttl_seconds: float,
    ) -> None:
        if ttl_seconds <= 0:
            return
        now = _utc_now()
        encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        with transaction() as con:
            con.execute(
                """INSERT INTO association_cache(provider,cache_key,payload,fetched_at,expires_at)
                VALUES(?,?,?,?,?)
                ON CONFLICT(provider,cache_key) DO UPDATE SET
                payload=excluded.payload,fetched_at=excluded.fetched_at,expires_at=excluded.expires_at""",
                (
                    provider,
                    cache_key,
                    encoded,
                    _timestamp(now),
                    _timestamp(now + timedelta(seconds=ttl_seconds)),
                ),
            )
            keys = [
                item["cache_key"]
                for item in con.execute(
                    "SELECT cache_key FROM association_cache WHERE provider=? "
                    "ORDER BY fetched_at DESC,cache_key DESC",
                    (provider,),
                ).fetchall()
            ]
            for stale_key in keys[self.max_entries :]:
                con.execute(
                    "DELETE FROM association_cache WHERE provider=? AND cache_key=?",
                    (provider, stale_key),
                )


class RateLimiter:
    """Serialize requests and enforce a minimum interval between them."""

    def __init__(
        self,
        minimum_interval: float,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleeper: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ):
        self.minimum_interval = max(0.0, float(minimum_interval))
        self._clock = clock
        self._sleeper = sleeper
        self._last_request: float | None = None
        self._lock = asyncio.Lock()

    async def wait(self) -> None:
        async with self._lock:
            now = self._clock()
            if self._last_request is not None:
                delay = self.minimum_interval - (now - self._last_request)
                if delay > 0:
                    await self._sleeper(delay)
            self._last_request = self._clock()


def begin_association_run(provider: str, *, seed_count: int = 0) -> str:
    run_id = uuid4().hex
    with transaction() as con:
        con.execute(
            "INSERT INTO association_runs(id,provider,status,seed_count) VALUES(?,?,?,?)",
            (run_id, provider, "running", seed_count),
        )
    return run_id


def finish_association_run(
    run_id: str,
    *,
    status: str,
    edge_count: int = 0,
    error: str | None = None,
) -> None:
    with transaction() as con:
        con.execute(
            "UPDATE association_runs SET status=?,edge_count=?,error=?,finished_at=CURRENT_TIMESTAMP WHERE id=?",
            (status, edge_count, error[:1000] if error else None, run_id),
        )


def reconcile_interrupted_association_runs(
    *, error: str = _INTERRUPTED_ASSOCIATION_RUN_ERROR
) -> int:
    """Mark orphaned running association runs as failed with a terminal timestamp."""

    with connect() as con:
        if not con.execute(
            "SELECT 1 FROM association_runs WHERE status='running' LIMIT 1"
        ).fetchone():
            return 0
    message = (error or _INTERRUPTED_ASSOCIATION_RUN_ERROR)[:1000]
    with transaction() as con:
        updated = con.execute(
            """
            UPDATE association_runs
            SET status='failed',
                error=COALESCE(NULLIF(error, ''), ?),
                finished_at=COALESCE(finished_at, CURRENT_TIMESTAMP)
            WHERE status='running'
            """,
            (message,),
        ).rowcount
    return max(0, int(updated or 0))


def _finish_cancelled_association_run(run_id: str, error: str) -> None:
    claim = active_job_claim()
    lock = database_lock()
    if lock.is_deleted or lock.is_restoring():
        return
    with lock.try_shared(allow_during_quiesce=False) as acquired:
        if not acquired:
            return
        if claim is None:
            finish_association_run(run_id, status="failed", error=error)
            return
        if (
            claim.generation is not None
            and profile_restore_generation(claim.db_path) != claim.generation
        ):
            raise RestoreEpochError(
                "Profile restore generation changed during cancellation cleanup"
            )
        claim_token = _ACTIVE_JOB_CLAIM.set(None)
        try:
            with bind_restore_epoch(claim.epoch):
                finish_association_run(run_id, status="failed", error=error)
        finally:
            _ACTIVE_JOB_CLAIM.reset(claim_token)


def record_association_request(provider: str, request_key: str, status: str) -> None:
    with transaction() as con:
        con.execute(
            "INSERT INTO association_requests(provider,request_key,status) VALUES(?,?,?)",
            (provider, request_key[:500], status[:100]),
        )


def _ensure_association_source(con, provider: str) -> int | None:
    normalized = str(provider or "").strip()[:100]
    if not normalized:
        return None
    url = f"association://{normalized}"
    con.execute(
        """INSERT OR IGNORE INTO sources(name,url,kind,enabled,is_default,lifecycle)
        VALUES(?,?,?,?,?,?)""",
        (
            f"Association · {normalized}",
            url,
            "association",
            0,
            0,
            "permanent",
        ),
    )
    source = con.execute("SELECT id FROM sources WHERE url=?", (url,)).fetchone()
    if source is None:
        return None
    return int(source[0])


def _sanitize_association_error(error: object, *, limit: int = 400) -> str:
    cleaned = safe_error_message(error, limit=max(limit * 2, 1000))
    cleaned = _ASSOCIATION_TOKEN_RE.sub("[redacted]", cleaned)
    cleaned = _ASSOCIATION_BEARER_RE.sub("Bearer [redacted]", cleaned)
    cleaned = _ASSOCIATION_BASIC_RE.sub("Basic [redacted]", cleaned)
    cleaned = _ASSOCIATION_CREDENTIAL_KV_RE.sub("[redacted]", cleaned)
    cleaned = _ASSOCIATION_URL_USERINFO_RE.sub(r"\1[redacted]@", cleaned)
    if (
        "Traceback (most recent call last)" in cleaned
        or _ASSOCIATION_STACK_TRACE_RE.search(cleaned)
        or _ASSOCIATION_INTERNAL_EXCEPTION_RE.search(cleaned)
        or _ASSOCIATION_LOCAL_PATH_RE.search(cleaned)
    ):
        return _ASSOCIATION_ERROR_FALLBACK
    collapsed = re.sub(r"[\x00-\x1f\x7f\s]+", " ", cleaned).strip()
    return (collapsed or _ASSOCIATION_ERROR_FALLBACK)[:limit]


def _record_association_source_health(
    provider: str,
    *,
    last_status: str,
    update_last_scanned: bool,
) -> None:
    with transaction() as con:
        source_id = _ensure_association_source(con, provider)
        if source_id is None:
            return
        if update_last_scanned:
            con.execute(
                "UPDATE sources SET last_status=?, last_scanned_at=CURRENT_TIMESTAMP, "
                "last_attempted_at=CURRENT_TIMESTAMP WHERE id=?",
                (last_status, source_id),
            )
        else:
            con.execute(
                "UPDATE sources SET last_status=?, last_attempted_at=CURRENT_TIMESTAMP "
                "WHERE id=?",
                (last_status, source_id),
            )


def persist_associations(
    associations: Sequence[Association], *, run_id: str | None = None
) -> int:
    """Persist candidates and their provider evidence without changing scores."""

    if not associations:
        return 0
    persisted = 0
    source_ids: dict[str, int] = {}
    with transaction() as con:
        for association in associations:
            title = str(association.title or "").strip()[:500]
            author = str(association.author or "").strip()[:300]
            if not title or not author:
                continue
            provider = str(association.provider or "").strip()[:100]
            external_id = str(association.external_id or "").strip()[:300]
            if not provider or not external_id:
                continue
            if provider not in source_ids:
                source_id = _ensure_association_source(con, provider)
                if source_id is None:
                    continue
                source_ids[provider] = source_id
            key = normalize_key(title, author)
            isbn13, isbn10 = isbn_parts(association.isbn)
            con.execute(
                """INSERT INTO candidates(
                    title,author,source_url,source_id,status,isbn13,isbn10,normalized_key
                ) VALUES(?,?,?,?,?,?,?,?)
                ON CONFLICT(normalized_key) DO UPDATE SET
                    isbn13=CASE WHEN candidates.isbn13='' AND excluded.isbn13!=''
                        THEN excluded.isbn13 ELSE candidates.isbn13 END,
                    isbn10=CASE WHEN candidates.isbn10='' AND excluded.isbn10!=''
                        THEN excluded.isbn10 ELSE candidates.isbn10 END""",
                (
                    title,
                    author,
                    association.source_url[:1000],
                    source_ids[provider],
                    "new",
                    isbn13,
                    isbn10,
                    key,
                ),
            )
            candidate = con.execute(
                "SELECT id,source_url FROM candidates WHERE normalized_key=?", (key,)
            ).fetchone()
            if candidate is None:
                continue
            candidate_id = int(candidate[0])
            upsert_candidate_source(
                con,
                candidate_id,
                source_ids[provider],
                association.source_url[:1000],
            )
            if (
                provider == OPEN_LIBRARY_LISTS_PROVIDER
                and _is_openlibrary_list_url(candidate["source_url"])
                and association.source_url
            ):
                try:
                    replacement = urlsplit(association.source_url)
                except ValueError:
                    replacement = None
                if (
                    replacement
                    and replacement.scheme == "https"
                    and (replacement.hostname or "").casefold().rstrip(".")
                    in {"openlibrary.org", "www.openlibrary.org"}
                ):
                    con.execute(
                        "UPDATE candidates SET source_url=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
                        (association.source_url[:1000], candidate_id),
                    )
            metadata = json.dumps(
                dict(association.metadata), ensure_ascii=False, separators=(",", ":")
            )
            con.execute(
                """INSERT INTO association_evidence(
                    provider,seed_read_id,candidate_id,external_id,provider_rank,
                    source_url,metadata_json,run_id,expires_at
                ) VALUES(?,?,?,?,?,?,?,?,?)
                ON CONFLICT(provider,seed_read_id,external_id) DO UPDATE SET
                    candidate_id=excluded.candidate_id,
                    provider_rank=excluded.provider_rank,
                    source_url=excluded.source_url,
                    metadata_json=excluded.metadata_json,
                    run_id=excluded.run_id,
                    fetched_at=CURRENT_TIMESTAMP,
                    expires_at=excluded.expires_at""",
                (
                    provider,
                    int(association.seed_read_id),
                    candidate_id,
                    external_id,
                    association.rank,
                    association.source_url[:1000],
                    metadata,
                    run_id,
                    association.expires_at,
                ),
            )
            persisted += 1
    return persisted


async def run_association_provider(
    provider: AssociationProvider,
    reads: Sequence[Mapping[str, Any]],
    *,
    persist: bool = True,
) -> AssociationRunResult:
    """Run, optionally persist, and audit a provider without scoring results."""

    seeds = select_seed_reads(reads)
    run_id = await run_fenced_write_stage(
        begin_association_run, provider.provider, seed_count=len(seeds)
    )
    try:
        # Providers bound and select their own discovery seeds. They also need
        # the complete library to exclude low-rated, unrated, and non-seed reads.
        associations = await provider.collect(reads)
        persisted = (
            await run_fenced_write_stage(
                persist_associations, associations, run_id=run_id
            )
            if persist
            else 0
        )
    except asyncio.CancelledError:
        try:
            await asyncio.to_thread(
                _finish_cancelled_association_run,
                run_id,
                _INTERRUPTED_ASSOCIATION_RUN_ERROR,
            )
        except (Exception, asyncio.CancelledError):
            LOGGER.debug(
                "Could not mark cancelled association run %s as failed",
                run_id,
                exc_info=True,
            )
        raise
    except (RestoreEpochError, JobClaimError, ProfileDeletedError):
        raise
    except Exception as exc:
        await run_fenced_write_stage(
            finish_association_run, run_id, status="failed", error=str(exc)
        )
        if persist:
            await run_fenced_write_stage(
                _record_association_source_health,
                provider.provider,
                last_status=f"error:{_sanitize_association_error(exc)}",
                update_last_scanned=False,
            )
        raise
    await run_fenced_write_stage(
        finish_association_run,
        run_id,
        status="complete",
        edge_count=len(associations),
    )
    if persist:
        await run_fenced_write_stage(
            _record_association_source_health,
            provider.provider,
            last_status=f"ok:{persisted}" if persisted > 0 else "empty:0",
            update_last_scanned=persisted > 0,
        )
    return AssociationRunResult(
        id=run_id,
        provider=provider.provider,
        status="complete",
        seeds=len(seeds),
        edges=len(associations),
        persisted=persisted,
    )
