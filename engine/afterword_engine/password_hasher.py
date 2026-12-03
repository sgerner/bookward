"""Bounded async Argon2id worker pool with cross-loop, cancellation-, and disconnect-safe admission."""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
import inspect
import secrets
import threading
from typing import Any, TypeVar

from argon2 import PasswordHasher

T = TypeVar("T")

PASSWORD_HASHER_CONCURRENCY = 2
_EXECUTOR_MAX_WORKERS = PASSWORD_HASHER_CONCURRENCY
PASSWORD_HASHER_WAIT_SECONDS = 5.0
PASSWORD_HASHER = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=2)
DUMMY_PASSWORD_HASH = PASSWORD_HASHER.hash(secrets.token_urlsafe(32))

DisconnectChecker = Callable[[], bool | Awaitable[bool]]


class PasswordHasherBusyError(RuntimeError):
    """Raised when the bounded Argon2id worker queue exceeds its wait budget."""

    def __init__(self, retry_after_seconds: int = 1):
        self.retry_after_seconds = max(1, int(retry_after_seconds))
        super().__init__("Password verification is busy. Try again shortly.")


class PasswordRequestAbortedError(RuntimeError):
    """Raised when a client disconnects before password hashing begins."""

    def __init__(self) -> None:
        super().__init__("Client disconnected before password verification completed.")


class _AdmissionWaiter:
    """Per-caller waiter registered on the process-wide Argon2 admission queue."""

    __slots__ = ("done", "future", "granted", "limit", "loop")

    def __init__(self, loop: asyncio.AbstractEventLoop, limit: int) -> None:
        self.loop = loop
        self.limit = limit
        self.future: asyncio.Future[bool] = loop.create_future()
        self.done = False
        self.granted = False


_PASSWORD_HASHER_EXECUTOR = ThreadPoolExecutor(
    max_workers=_EXECUTOR_MAX_WORKERS,
    thread_name_prefix="bookward-argon2",
)
_ADMISSION_LOCK = threading.Lock()
_IN_USE_PERMITS = 0
_ADMISSION_WAITERS: deque[_AdmissionWaiter] = deque()
_ACTIVE_HASHES = 0
_ACTIVE_HASHES_LOCK = threading.Lock()


def active_password_hashes() -> int:
    """Return the number of Argon2 worker threads currently executing a hash."""
    with _ACTIVE_HASHES_LOCK:
        return _ACTIVE_HASHES


def queued_password_hashes() -> int:
    """Return the number of pending tasks waiting inside the executor queue."""
    return _PASSWORD_HASHER_EXECUTOR._work_queue.qsize()


def in_use_password_permits() -> int:
    """Return the number of process-wide Argon2 admission permits currently held."""
    with _ADMISSION_LOCK:
        return _IN_USE_PERMITS


def pending_password_waiters() -> int:
    """Return the number of live coroutines waiting for an Argon2 admission permit across loops."""
    with _ADMISSION_LOCK:
        return sum(1 for waiter in _ADMISSION_WAITERS if not waiter.done)


def _resolve_waiter(fut: asyncio.Future[bool]) -> None:
    if not fut.done():
        fut.set_result(True)


def _prune_done_waiters_locked() -> None:
    while _ADMISSION_WAITERS and _ADMISSION_WAITERS[0].done:
        _ADMISSION_WAITERS.popleft()


def _release_permit() -> None:
    """Release one process-wide permit or atomically hand it to the next live waiter across loops."""
    global _IN_USE_PERMITS
    with _ADMISSION_LOCK:
        _IN_USE_PERMITS = max(0, _IN_USE_PERMITS - 1)
        while _ADMISSION_WAITERS:
            head = _ADMISSION_WAITERS[0]
            if head.done:
                _ADMISSION_WAITERS.popleft()
                continue
            if _IN_USE_PERMITS >= head.limit:
                break
            _ADMISSION_WAITERS.popleft()
            if head.loop.is_closed():
                head.done = True
                continue
            try:
                head.loop.call_soon_threadsafe(_resolve_waiter, head.future)
            except RuntimeError:
                head.done = True
                continue
            _IN_USE_PERMITS += 1
            head.done = True
            head.granted = True
            break


async def _acquire_permit(limit: int, wait_seconds: float) -> None:
    """Acquire one process-wide Argon2 permit shared across all event loops in the process."""
    global _IN_USE_PERMITS
    loop = asyncio.get_running_loop()
    capped_limit = min(_EXECUTOR_MAX_WORKERS, max(1, int(limit)))

    with _ADMISSION_LOCK:
        _prune_done_waiters_locked()
        if not _ADMISSION_WAITERS and _IN_USE_PERMITS < capped_limit:
            _IN_USE_PERMITS += 1
            return
        if wait_seconds <= 0.0:
            raise PasswordHasherBusyError(1)
        waiter = _AdmissionWaiter(loop, capped_limit)
        _ADMISSION_WAITERS.append(waiter)

    try:
        async with asyncio.timeout(wait_seconds):
            await waiter.future
    except TimeoutError as exc:
        should_release = False
        with _ADMISSION_LOCK:
            if waiter.granted:
                should_release = True
            else:
                waiter.done = True
                try:
                    _ADMISSION_WAITERS.remove(waiter)
                except ValueError:
                    pass
        if should_release:
            _release_permit()
        raise PasswordHasherBusyError(1) from exc
    except BaseException:
        should_release = False
        with _ADMISSION_LOCK:
            if waiter.granted:
                should_release = True
            else:
                waiter.done = True
                try:
                    _ADMISSION_WAITERS.remove(waiter)
                except ValueError:
                    pass
        if should_release:
            _release_permit()
        raise


async def is_disconnect_signaled(
    is_disconnected: DisconnectChecker | None,
) -> bool:
    """Return True when an optional ASGI disconnect probe reports a closed client."""
    if is_disconnected is None:
        return False
    outcome = is_disconnected()
    if inspect.isawaitable(outcome):
        return bool(await outcome)
    return bool(outcome)


def _tracked_call(fn: Callable[..., T], *args: Any) -> T:
    global _ACTIVE_HASHES
    with _ACTIVE_HASHES_LOCK:
        _ACTIVE_HASHES += 1
    try:
        return fn(*args)
    finally:
        with _ACTIVE_HASHES_LOCK:
            _ACTIVE_HASHES -= 1


async def run_password_hasher(
    fn: Callable[..., T],
    *args: Any,
    wait_seconds: float | None = None,
    concurrency: int | None = None,
    is_disconnected: DisconnectChecker | None = None,
) -> T:
    """Execute ``fn(*args)`` on the process-wide bounded Argon2 pool.

    Admission is shared across all event loops in the process so concurrent loops
    cannot queue unbounded work in ``_PASSWORD_HASHER_EXECUTOR``. Permits are
    released by the ``concurrent.futures.Future`` completion callback rather than
    on coroutine exit, so cancelling an awaiting task (or closing its event loop)
    while an Argon2 C-extension call is executing holds the slot until the worker
    thread finishes.
    """
    if await is_disconnect_signaled(is_disconnected):
        raise PasswordRequestAbortedError()

    effective_concurrency = min(
        _EXECUTOR_MAX_WORKERS,
        max(
            1,
            int(PASSWORD_HASHER_CONCURRENCY if concurrency is None else concurrency),
        ),
    )
    effective_wait = (
        PASSWORD_HASHER_WAIT_SECONDS
        if wait_seconds is None
        else max(0.0, float(wait_seconds))
    )

    await _acquire_permit(effective_concurrency, effective_wait)

    try:
        disconnected = await is_disconnect_signaled(is_disconnected)
    except BaseException:
        _release_permit()
        raise
    if disconnected:
        _release_permit()
        raise PasswordRequestAbortedError()

    released = False
    release_lock = threading.Lock()

    def _release_once(_fut: Any = None) -> None:
        nonlocal released
        with release_lock:
            if released:
                return
            released = True
        _release_permit()

    loop = asyncio.get_running_loop()
    try:
        cf_future = _PASSWORD_HASHER_EXECUTOR.submit(_tracked_call, fn, *args)
    except BaseException:
        _release_once()
        raise

    cf_future.add_done_callback(_release_once)
    aio_future = asyncio.wrap_future(cf_future, loop=loop)
    try:
        return await aio_future
    except asyncio.CancelledError:
        cf_future.cancel()
        raise
