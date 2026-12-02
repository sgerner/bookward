"""Bounded async Argon2id worker pool with cancellation- and disconnect-safe backpressure."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
import inspect
import secrets
import threading
from typing import Any, TypeVar
import weakref

from argon2 import PasswordHasher

T = TypeVar("T")

PASSWORD_HASHER_CONCURRENCY = 2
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


_PASSWORD_HASHER_EXECUTOR = ThreadPoolExecutor(
    max_workers=PASSWORD_HASHER_CONCURRENCY,
    thread_name_prefix="bookward-argon2",
)
_PASSWORD_HASHER_LIMITERS: weakref.WeakKeyDictionary[
    asyncio.AbstractEventLoop, tuple[int, asyncio.Semaphore]
] = weakref.WeakKeyDictionary()
_ACTIVE_HASHES = 0
_ACTIVE_HASHES_LOCK = threading.Lock()


def active_password_hashes() -> int:
    """Return the number of Argon2 worker threads currently executing a hash."""
    with _ACTIVE_HASHES_LOCK:
        return _ACTIVE_HASHES


def queued_password_hashes() -> int:
    """Return the number of pending tasks waiting inside the executor queue."""
    return _PASSWORD_HASHER_EXECUTOR._work_queue.qsize()


def _password_hasher_limiter(concurrency: int) -> asyncio.Semaphore:
    effective = max(1, int(concurrency))
    loop = asyncio.get_running_loop()
    entry = _PASSWORD_HASHER_LIMITERS.get(loop)
    if entry is None or (entry[0] != effective and active_password_hashes() == 0):
        limiter = asyncio.Semaphore(effective)
        _PASSWORD_HASHER_LIMITERS[loop] = (effective, limiter)
        return limiter
    return entry[1]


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
    """Execute ``fn(*args)`` on the bounded Argon2 pool.

    Semaphore permits are released by the ``concurrent.futures.Future`` completion
    callback rather than on coroutine exit. If an awaiting task is cancelled while
    an Argon2 C-extension call is already executing on a worker thread, that permit
    remains held until the worker thread finishes, preventing cancelled requests
    from queuing unbounded work or exceeding ``PASSWORD_HASHER_CONCURRENCY``.
    """
    if await is_disconnect_signaled(is_disconnected):
        raise PasswordRequestAbortedError()

    effective_concurrency = (
        PASSWORD_HASHER_CONCURRENCY if concurrency is None else max(1, int(concurrency))
    )
    effective_wait = (
        PASSWORD_HASHER_WAIT_SECONDS if wait_seconds is None else max(0.0, float(wait_seconds))
    )
    loop = asyncio.get_running_loop()
    limiter = _password_hasher_limiter(effective_concurrency)

    acquired = False
    try:
        async with asyncio.timeout(effective_wait):
            await limiter.acquire()
            acquired = True
    except TimeoutError as exc:
        if acquired:
            limiter.release()
        raise PasswordHasherBusyError(1) from exc
    except BaseException:
        if acquired:
            limiter.release()
        raise

    try:
        disconnected = await is_disconnect_signaled(is_disconnected)
    except BaseException:
        limiter.release()
        raise
    if disconnected:
        limiter.release()
        raise PasswordRequestAbortedError()

    released = False
    release_lock = threading.Lock()

    def _release_once(_fut: Any = None) -> None:
        nonlocal released
        with release_lock:
            if released:
                return
            released = True
        try:
            loop.call_soon_threadsafe(limiter.release)
        except RuntimeError:
            # Event loop already closed during teardown.
            pass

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
