"""Verification of bounded async Argon2id hashing across saturated, cancelled, and disconnected requests."""

from __future__ import annotations

import asyncio
import hashlib
import inspect
from pathlib import Path
import threading
import uuid

import httpx
import pytest

from afterword_engine import main as engine_main, password_hasher, profiles
from afterword_engine.config import settings
from afterword_engine.database import initialize
from afterword_engine.main import app
from afterword_engine.tenancy import profile_scope

OWNER_CRED = f"owner-fixture-{uuid.uuid4().hex}"  # ggignore
WRONG_CRED = f"wrong-fixture-{uuid.uuid4().hex}"  # ggignore


@pytest.fixture()
def identity_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)
    profiles.initialize_auth()
    admin = profiles.create_first_admin("owner", OWNER_CRED)
    initialize(seed_demo=False)
    return admin


@pytest.mark.production_kdf
def test_password_routes_are_async_and_enforce_bounded_argon2_pool_and_503_retry_after(
    identity_store, monkeypatch
):
    password_routes = (
        engine_main.local_login,
        engine_main.initial_admin_setup,
        engine_main.change_password,
        engine_main.auth_reset_history,
        engine_main.auth_delete_account,
        engine_main.admin_create_account,
        engine_main.admin_reset_password,
        engine_main.admin_delete_account,
    )
    for handler in password_routes:
        assert inspect.iscoroutinefunction(handler), f"{handler.__name__} must be async def"

    assert password_hasher.PASSWORD_HASHER.time_cost == 3
    assert password_hasher.PASSWORD_HASHER.memory_cost == 65536
    assert password_hasher.PASSWORD_HASHER.parallelism == 2
    assert password_hasher.PASSWORD_HASHER_CONCURRENCY == 2
    assert password_hasher.PASSWORD_HASHER_WAIT_SECONDS == 5.0

    proxy_token = f"svc-{uuid.uuid4().hex}"
    monkeypatch.setattr(settings, "service_secret", proxy_token)
    reader_cred = f"reader-{uuid.uuid4().hex}"
    next_cred = f"next-{uuid.uuid4().hex}"
    reader = profiles.create_account("pool-reader", reader_cred)
    with profile_scope(reader["profile_id"]):
        initialize(seed_demo=False)
    reader_session, _ = profiles.create_session(reader["id"])
    admin_session, _ = profiles.create_session(identity_store["id"])

    # Seed a rate-limited IP and rate-limited session so we can prove 429 returns before the semaphore.
    locked_ip = "198.51.100.77"
    locked_reader = profiles.create_account("locked-reader", reader_cred)
    locked_session, _ = profiles.create_session(locked_reader["id"])
    for _ in range(profiles.LOGIN_FAILURE_LIMIT):
        assert profiles.authenticate_local("owner", WRONG_CRED, locked_ip) is None
        assert (
            profiles.authenticate_local(
                "locked-reader",
                WRONG_CRED,
                f"session:{hashlib.sha256(locked_session.encode()).hexdigest()}",
                scope="session",
                client_address="198.51.100.78",
            )
            is None
        )

    real_hasher = profiles.PASSWORD_HASHER
    slots_entered = threading.Event()
    release_slots = threading.Event()
    entered_count = 0
    active_count = 0
    peak_active = 0
    seen_threads: set[str] = set()
    count_lock = threading.Lock()

    class BlockingHasher:
        def _block(self):
            nonlocal entered_count, active_count, peak_active
            with count_lock:
                entered_count += 1
                active_count += 1
                peak_active = max(peak_active, active_count)
                seen_threads.add(threading.current_thread().name)
                if entered_count >= 2:
                    slots_entered.set()
            try:
                release_slots.wait(timeout=10)
            finally:
                with count_lock:
                    active_count -= 1

        def verify(self, encoded, candidate):
            self._block()
            return real_hasher.verify(encoded, candidate)

        def hash(self, candidate):
            self._block()
            return real_hasher.hash(candidate)

        def check_needs_rehash(self, encoded):
            return real_hasher.check_needs_rehash(encoded)

    monkeypatch.setattr(profiles, "PASSWORD_HASHER", BlockingHasher())
    monkeypatch.setattr(profiles, "PASSWORD_HASHER_WAIT_SECONDS", 0.08)

    async def exercise_saturated_pool():
        transport = httpx.ASGITransport(app=app)
        base_headers = {"x-bookward-service": proxy_token}
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver", headers=base_headers
        ) as ac:
            holder_1 = asyncio.create_task(
                ac.post(
                    "/auth/login",
                    json={"username": "owner", "password": OWNER_CRED},
                    headers={"x-bookward-client-ip": "203.0.113.10"},
                )
            )
            holder_2 = asyncio.create_task(
                ac.post(
                    "/auth/login",
                    json={"username": "unknown-person", "password": WRONG_CRED},
                    headers={"x-bookward-client-ip": "203.0.113.11"},
                )
            )
            assert await asyncio.to_thread(slots_entered.wait, 5.0)
            assert all(name.startswith("bookward-argon2") for name in seen_threads)
            assert password_hasher.queued_password_hashes() == 0

            # Reader endpoints stay responsive while both Argon2 slots are occupied.
            me_resp = await ac.get(
                "/auth/me", headers={"x-bookward-session": reader_session}
            )
            assert me_resp.status_code == 200
            overview_resp = await ac.get(
                "/api/overview", headers={"x-bookward-session": reader_session}
            )
            assert overview_resp.status_code == 200

            # Rate-limited login and /account endpoints return 429 immediately before semaphore wait.
            login_429 = await ac.post(
                "/auth/login",
                json={"username": "owner", "password": OWNER_CRED},
                headers={"x-bookward-client-ip": locked_ip},
            )
            assert login_429.status_code == 429
            assert int(login_429.headers["retry-after"]) > 0

            pw_429 = await ac.post(
                "/auth/password/change",
                json={"current_password": WRONG_CRED, "new_password": next_cred},
                headers={
                    "x-bookward-session": locked_session,
                    "x-bookward-client-ip": "198.51.100.78",
                },
            )
            assert pw_429.status_code == 429

            reset_429 = await ac.post(
                "/auth/account/reset-history",
                json={"current_password": WRONG_CRED, "confirm": "RESET"},
                headers={
                    "x-bookward-session": locked_session,
                    "x-bookward-client-ip": "198.51.100.78",
                },
            )
            assert reset_429.status_code == 429

            delete_429 = await ac.request(
                "DELETE",
                "/auth/account",
                json={"current_password": WRONG_CRED, "confirm": "DELETE"},
                headers={
                    "x-bookward-session": locked_session,
                    "x-bookward-client-ip": "198.51.100.78",
                },
            )
            assert delete_429.status_code == 429

            # Saturated Argon2 queue returns 503 with Cache-Control: no-store and Retry-After: 1.
            busy_checks = [
                await ac.post(
                    "/auth/login",
                    json={"username": "owner", "password": OWNER_CRED},
                    headers={"x-bookward-client-ip": "203.0.113.90"},
                ),
                await ac.post(
                    "/auth/password/change",
                    json={"current_password": reader_cred, "new_password": next_cred},
                    headers={
                        "x-bookward-session": reader_session,
                        "x-bookward-client-ip": "203.0.113.91",
                    },
                ),
                await ac.post(
                    "/auth/account/reset-history",
                    json={"current_password": reader_cred, "confirm": "RESET"},
                    headers={
                        "x-bookward-session": reader_session,
                        "x-bookward-client-ip": "203.0.113.91",
                    },
                ),
                await ac.request(
                    "DELETE",
                    "/auth/account",
                    json={"current_password": reader_cred, "confirm": "DELETE"},
                    headers={
                        "x-bookward-session": reader_session,
                        "x-bookward-client-ip": "203.0.113.91",
                    },
                ),
                await ac.post(
                    "/admin/accounts",
                    json={
                        "username": "queued-user",
                        "password": next_cred,
                        "display_name": "Queued",
                        "role": "user",
                    },
                    headers={"x-bookward-session": admin_session},
                ),
                await ac.post(
                    f"/admin/accounts/{reader['id']}/password",
                    json={"password": next_cred},
                    headers={"x-bookward-session": admin_session},
                ),
                await ac.request(
                    "DELETE",
                    f"/admin/accounts/{reader['id']}",
                    json={
                        "confirm_username": "pool-reader",
                        "current_password": OWNER_CRED,
                    },
                    headers={"x-bookward-session": admin_session},
                ),
            ]
            for resp in busy_checks:
                assert resp.status_code == 503
                assert resp.headers["cache-control"] == "no-store"
                assert resp.headers["retry-after"] == "1"
                assert resp.json()["detail"] == "Password verification is busy. Try again shortly."

            assert peak_active == 2
            assert password_hasher.queued_password_hashes() == 0

            release_slots.set()
            res_1, res_2 = await asyncio.gather(holder_1, holder_2)
            assert res_1.status_code == 200
            assert res_2.status_code == 401

    asyncio.run(exercise_saturated_pool())


def test_cancelled_and_disconnected_requests_bound_concurrent_hashes_and_preserve_permits(
    identity_store, monkeypatch
):
    proxy_token = f"svc-{uuid.uuid4().hex}"
    monkeypatch.setattr(settings, "service_secret", proxy_token)

    real_hasher = profiles.PASSWORD_HASHER
    both_entered = threading.Event()
    release_first_wave = threading.Event()
    count_lock = threading.Lock()
    active_count = 0
    peak_active = 0
    started_count = 0
    max_queue_depth = 0
    gate_first_wave = True

    class CancellationProbeHasher:
        def _run_gated(self):
            nonlocal active_count, peak_active, started_count, max_queue_depth
            with count_lock:
                started_count += 1
                active_count += 1
                peak_active = max(peak_active, active_count)
                max_queue_depth = max(
                    max_queue_depth, password_hasher.queued_password_hashes()
                )
                if active_count >= 2:
                    both_entered.set()
                should_wait = gate_first_wave
            try:
                if should_wait:
                    release_first_wave.wait(timeout=10)
            finally:
                with count_lock:
                    active_count -= 1

        def verify(self, encoded, candidate):
            self._run_gated()
            return real_hasher.verify(encoded, candidate)

        def hash(self, candidate):
            self._run_gated()
            return real_hasher.hash(candidate)

        def check_needs_rehash(self, encoded):
            return real_hasher.check_needs_rehash(encoded)

    monkeypatch.setattr(profiles, "PASSWORD_HASHER", CancellationProbeHasher())
    monkeypatch.setattr(profiles, "PASSWORD_HASHER_WAIT_SECONDS", 0.06)

    async def exercise_cancellation_and_disconnect():
        nonlocal gate_first_wave

        # 1) Pre-signaled client disconnect aborts before acquiring a slot or running Argon2.
        with pytest.raises(password_hasher.PasswordRequestAbortedError):
            await profiles.authenticate_local_async(
                "owner",
                OWNER_CRED,
                "203.0.113.1",
                is_disconnected=lambda: True,
            )
        assert started_count == 0

        # 2) Start 2 concurrent hashes and cancel BOTH tasks mid-execution while worker threads
        # are still running Argon2. Their semaphore slots MUST remain held until the worker
        # threads complete, preventing subsequent requests from piling up in the executor queue.
        in_flight_1 = asyncio.create_task(
            profiles.authenticate_local_async("owner", OWNER_CRED, "203.0.113.2")
        )
        in_flight_2 = asyncio.create_task(
            profiles.authenticate_local_async("owner", WRONG_CRED, "203.0.113.3")
        )
        assert await asyncio.to_thread(both_entered.wait, 5.0)
        assert password_hasher.active_password_hashes() == 2

        in_flight_1.cancel()
        in_flight_2.cancel()
        results = await asyncio.gather(in_flight_1, in_flight_2, return_exceptions=True)
        assert all(isinstance(item, asyncio.CancelledError) for item in results)
        # Worker threads are still executing C-level Argon2 work.
        assert password_hasher.active_password_hashes() == 2

        # 3) Launch 8 follow-up tasks while the 2 cancelled worker threads are still running:
        # 4 cancelled mid-wait + 4 allowed to hit the 60ms wait budget. None may start a hash
        # or enter _PASSWORD_HASHER_EXECUTOR._work_queue while both worker threads are busy.
        cancelled_waiters = [
            asyncio.create_task(
                profiles.authenticate_local_async(
                    "owner", OWNER_CRED, f"203.0.113.{20 + idx}"
                )
            )
            for idx in range(4)
        ]
        saturated_waiters = [
            asyncio.create_task(
                profiles.authenticate_local_async(
                    "owner", OWNER_CRED, f"203.0.113.{40 + idx}"
                )
            )
            for idx in range(4)
        ]
        await asyncio.sleep(0.015)
        assert started_count == 2
        assert password_hasher.queued_password_hashes() == 0

        for waiter in cancelled_waiters:
            waiter.cancel()
        cancelled_outcomes = await asyncio.gather(
            *cancelled_waiters, return_exceptions=True
        )
        assert all(
            isinstance(item, asyncio.CancelledError) for item in cancelled_outcomes
        )

        saturated_outcomes = await asyncio.gather(
            *saturated_waiters, return_exceptions=True
        )
        assert all(
            isinstance(item, password_hasher.PasswordHasherBusyError)
            for item in saturated_outcomes
        )
        assert started_count == 2
        assert peak_active == 2
        assert max_queue_depth == 0

        # 4) Queue a client that disconnects while waiting for a busy slot: once the first wave
        # finishes, it must release its permit immediately without starting a 3rd hash.
        disconnected_flag = False

        async def disconnect_probe() -> bool:
            return disconnected_flag

        disconnecting_waiter = asyncio.create_task(
            profiles.authenticate_local_async(
                "owner",
                OWNER_CRED,
                "203.0.113.99",
                is_disconnected=disconnect_probe,
            )
        )
        await asyncio.sleep(0.01)
        disconnected_flag = True
        gate_first_wave = False
        release_first_wave.set()

        with pytest.raises(password_hasher.PasswordRequestAbortedError):
            await disconnecting_waiter
        assert started_count == 2

        # Wait briefly for both worker completion callbacks to return permits to the event loop,
        # then verify full concurrency (2 simultaneous HTTP logins) succeeds cleanly.
        deadline = asyncio.get_running_loop().time() + 2.0
        while password_hasher.active_password_hashes() > 0:
            assert asyncio.get_running_loop().time() < deadline
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.01)

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://testserver",
            headers={"x-bookward-service": proxy_token},
        ) as ac:
            ok_1, ok_2 = await asyncio.gather(
                ac.post(
                    "/auth/login",
                    json={"username": "owner", "password": OWNER_CRED},
                    headers={"x-bookward-client-ip": "203.0.113.101"},
                ),
                ac.post(
                    "/auth/login",
                    json={"username": "owner", "password": WRONG_CRED},
                    headers={"x-bookward-client-ip": "203.0.113.102"},
                ),
            )
            assert ok_1.status_code == 200
            assert ok_2.status_code == 401

        assert peak_active <= 2
        assert max_queue_depth == 0

    asyncio.run(exercise_cancellation_and_disconnect())
