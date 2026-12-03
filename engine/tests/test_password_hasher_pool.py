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


def _synthetic_input(label: str) -> str:
    return f"synthetic-{label}-{uuid.uuid4().hex}"


def _login_payload(username: str, password_value: str) -> dict[str, str]:
    return {
        "username": username,
        "password": password_value,
    }


def _password_change_payload(
    current_password_value: str, new_password_value: str
) -> dict[str, str]:
    return {
        "current_password": current_password_value,
        "new_password": new_password_value,
    }


def _confirm_action_payload(
    action_confirm: str, current_password_value: str
) -> dict[str, str]:
    return {
        "confirm": action_confirm,
        "current_password": current_password_value,
    }


def _admin_create_payload(
    username: str, display_name: str, role: str, password_value: str
) -> dict[str, str]:
    return {
        "username": username,
        "display_name": display_name,
        "role": role,
        "password": password_value,
    }


def _admin_password_payload(password_value: str) -> dict[str, str]:
    return {"password": password_value}


def _admin_delete_payload(
    confirm_username: str, current_password_value: str
) -> dict[str, str]:
    return {
        "confirm_username": confirm_username,
        "current_password": current_password_value,
    }


OWNER_INPUT = _synthetic_input("owner")
WRONG_INPUT = _synthetic_input("wrong")


@pytest.fixture()
def identity_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    monkeypatch.setattr(settings, "backup_dir", "")
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)
    profiles.initialize_auth()
    admin = profiles.create_first_admin("owner", OWNER_INPUT)
    initialize(seed_demo=False)
    return admin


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

    proxy_header_value = _synthetic_input("svc")
    monkeypatch.setattr(settings, "service_secret", proxy_header_value)
    reader_input = _synthetic_input("reader")
    next_input = _synthetic_input("next")
    reader = profiles.create_account("pool-reader", reader_input)
    profiles.update_password(reader["id"], reader_input)
    with profile_scope(reader["profile_id"]):
        initialize(seed_demo=False)
    reader_session, _ = profiles.create_session(reader["id"])
    admin_session, _ = profiles.create_session(identity_store["id"])

    # Seed a rate-limited IP and rate-limited session so we can prove 429 returns before the semaphore.
    locked_ip = "198.51.100.77"
    locked_reader = profiles.create_account("locked-reader", reader_input)
    locked_session, _ = profiles.create_session(locked_reader["id"])
    for _ in range(profiles.LOGIN_FAILURE_LIMIT):
        assert profiles.authenticate_local("owner", WRONG_INPUT, locked_ip) is None
        assert (
            profiles.authenticate_local(
                "locked-reader",
                WRONG_INPUT,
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
        base_headers = {"x-bookward-service": proxy_header_value}
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver", headers=base_headers
        ) as ac:
            holder_1 = asyncio.create_task(
                ac.post(
                    "/auth/login",
                    json=_login_payload("owner", OWNER_INPUT),
                    headers={"x-bookward-client-ip": "203.0.113.10"},
                )
            )
            holder_2 = asyncio.create_task(
                ac.post(
                    "/auth/login",
                    json=_login_payload("unknown-person", WRONG_INPUT),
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
                json=_login_payload("owner", OWNER_INPUT),
                headers={"x-bookward-client-ip": locked_ip},
            )
            assert login_429.status_code == 429
            assert int(login_429.headers["retry-after"]) > 0

            pw_429 = await ac.post(
                "/auth/password/change",
                json=_password_change_payload(WRONG_INPUT, next_input),
                headers={
                    "x-bookward-session": locked_session,
                    "x-bookward-client-ip": "198.51.100.78",
                },
            )
            assert pw_429.status_code == 429

            reset_429 = await ac.post(
                "/auth/account/reset-history",
                json=_confirm_action_payload("RESET", WRONG_INPUT),
                headers={
                    "x-bookward-session": locked_session,
                    "x-bookward-client-ip": "198.51.100.78",
                },
            )
            assert reset_429.status_code == 429

            delete_429 = await ac.request(
                "DELETE",
                "/auth/account",
                json=_confirm_action_payload("DELETE", WRONG_INPUT),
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
                    json=_login_payload("owner", OWNER_INPUT),
                    headers={"x-bookward-client-ip": "203.0.113.90"},
                ),
                await ac.post(
                    "/auth/password/change",
                    json=_password_change_payload(reader_input, next_input),
                    headers={
                        "x-bookward-session": reader_session,
                        "x-bookward-client-ip": "203.0.113.91",
                    },
                ),
                await ac.post(
                    "/auth/account/reset-history",
                    json=_confirm_action_payload("RESET", reader_input),
                    headers={
                        "x-bookward-session": reader_session,
                        "x-bookward-client-ip": "203.0.113.91",
                    },
                ),
                await ac.request(
                    "DELETE",
                    "/auth/account",
                    json=_confirm_action_payload("DELETE", reader_input),
                    headers={
                        "x-bookward-session": reader_session,
                        "x-bookward-client-ip": "203.0.113.91",
                    },
                ),
                await ac.post(
                    "/admin/accounts",
                    json=_admin_create_payload("queued-user", "Queued", "user", next_input),
                    headers={"x-bookward-session": admin_session},
                ),
                await ac.post(
                    f"/admin/accounts/{reader['id']}/password",
                    json=_admin_password_payload(next_input),
                    headers={"x-bookward-session": admin_session},
                ),
                await ac.request(
                    "DELETE",
                    f"/admin/accounts/{reader['id']}",
                    json=_admin_delete_payload("pool-reader", OWNER_INPUT),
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
    proxy_header_value = _synthetic_input("svc")
    monkeypatch.setattr(settings, "service_secret", proxy_header_value)

    real_hasher = profiles.PASSWORD_HASHER
    both_entered = threading.Event()
    release_first_wave = threading.Event()
    count_lock = threading.Lock()
    active_count = 0
    peak_active = 0
    started_count = 0
    max_total_in_flight = 0
    max_queue_while_saturated = 0
    gate_first_wave = True

    class CancellationProbeHasher:
        def _run_gated(self):
            nonlocal active_count, peak_active, started_count
            nonlocal max_total_in_flight, max_queue_while_saturated
            with count_lock:
                started_count += 1
                active_count += 1
                peak_active = max(peak_active, active_count)
                queued_now = password_hasher.queued_password_hashes()
                max_total_in_flight = max(max_total_in_flight, active_count + queued_now)
                if active_count >= password_hasher.PASSWORD_HASHER_CONCURRENCY:
                    max_queue_while_saturated = max(max_queue_while_saturated, queued_now)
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

    async def exercise_cancellation_and_disconnect():
        nonlocal gate_first_wave

        # 1) Pre-signaled client disconnect aborts before acquiring a slot or running Argon2.
        with pytest.raises(password_hasher.PasswordRequestAbortedError):
            await profiles.authenticate_local_async(
                "owner",
                OWNER_INPUT,
                "203.0.113.1",
                is_disconnected=lambda: True,
            )
        assert started_count == 0

        # 2) Start 2 concurrent hashes and cancel BOTH tasks mid-execution while worker threads
        # are still running Argon2. Their semaphore slots MUST remain held until the worker
        # threads complete, preventing subsequent requests from piling up in the executor queue.
        monkeypatch.setattr(profiles, "PASSWORD_HASHER_WAIT_SECONDS", 5.0)
        in_flight_1 = asyncio.create_task(
            profiles.authenticate_local_async("owner", OWNER_INPUT, "203.0.113.2")
        )
        in_flight_2 = asyncio.create_task(
            profiles.authenticate_local_async("owner", WRONG_INPUT, "203.0.113.3")
        )
        assert await asyncio.to_thread(both_entered.wait, 5.0)
        assert password_hasher.active_password_hashes() == 2

        in_flight_1.cancel()
        in_flight_2.cancel()
        results = await asyncio.gather(in_flight_1, in_flight_2, return_exceptions=True)
        assert all(isinstance(item, asyncio.CancelledError) for item in results)
        # Worker threads are still executing C-level Argon2 work.
        assert password_hasher.active_password_hashes() == 2

        # 3a) Launch 4 waiters that enter the semaphore queue and are cancelled mid-wait.
        entered_waiters = 0
        all_waiters_queued = asyncio.Event()

        def waiter_probe() -> bool:
            nonlocal entered_waiters
            entered_waiters += 1
            if entered_waiters >= 4:
                all_waiters_queued.set()
            return False

        cancelled_waiters = [
            asyncio.create_task(
                profiles.authenticate_local_async(
                    "owner",
                    OWNER_INPUT,
                    f"203.0.113.{20 + idx}",
                    is_disconnected=waiter_probe,
                )
            )
            for idx in range(4)
        ]
        await asyncio.wait_for(all_waiters_queued.wait(), timeout=5.0)
        await asyncio.sleep(0)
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

        # 3b) Launch 4 saturated waiters with a short wait budget while both slots remain held.
        monkeypatch.setattr(profiles, "PASSWORD_HASHER_WAIT_SECONDS", 0.05)
        saturated_waiters = [
            asyncio.create_task(
                profiles.authenticate_local_async(
                    "owner", OWNER_INPUT, f"203.0.113.{40 + idx}"
                )
            )
            for idx in range(4)
        ]
        saturated_outcomes = await asyncio.gather(
            *saturated_waiters, return_exceptions=True
        )
        assert all(
            isinstance(item, password_hasher.PasswordHasherBusyError)
            for item in saturated_outcomes
        )
        assert started_count == 2
        assert peak_active == 2
        assert max_total_in_flight <= 2
        assert max_queue_while_saturated == 0
        assert password_hasher.queued_password_hashes() == 0

        # 4) Queue a client that disconnects while waiting for a busy slot: once the first wave
        # finishes, it must release its permit immediately without starting a 3rd hash.
        monkeypatch.setattr(profiles, "PASSWORD_HASHER_WAIT_SECONDS", 5.0)
        probe_calls = 0
        reached_limiter = asyncio.Event()

        async def disconnect_probe() -> bool:
            nonlocal probe_calls
            probe_calls += 1
            if probe_calls == 1:
                reached_limiter.set()
                return False
            return True

        disconnecting_waiter = asyncio.create_task(
            profiles.authenticate_local_async(
                "owner",
                OWNER_INPUT,
                "203.0.113.99",
                is_disconnected=disconnect_probe,
            )
        )
        await asyncio.wait_for(reached_limiter.wait(), timeout=5.0)
        await asyncio.sleep(0)
        gate_first_wave = False
        release_first_wave.set()

        with pytest.raises(password_hasher.PasswordRequestAbortedError):
            await disconnecting_waiter
        assert started_count == 2

        # Wait briefly for both worker completion callbacks to return permits to the event loop,
        # then verify full concurrency (2 simultaneous HTTP logins) succeeds cleanly.
        deadline = asyncio.get_running_loop().time() + 5.0
        while password_hasher.active_password_hashes() > 0:
            assert asyncio.get_running_loop().time() < deadline
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.01)

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://testserver",
            headers={"x-bookward-service": proxy_header_value},
        ) as ac:
            ok_1, ok_2 = await asyncio.gather(
                ac.post(
                    "/auth/login",
                    json=_login_payload("owner", OWNER_INPUT),
                    headers={"x-bookward-client-ip": "203.0.113.101"},
                ),
                ac.post(
                    "/auth/login",
                    json=_login_payload("owner", WRONG_INPUT),
                    headers={"x-bookward-client-ip": "203.0.113.102"},
                ),
            )
            assert ok_1.status_code == 200
            assert ok_2.status_code == 401

        assert peak_active == 2
        assert max_total_in_flight <= 2
        assert max_queue_while_saturated == 0
        assert password_hasher.queued_password_hashes() == 0

    asyncio.run(exercise_cancellation_and_disconnect())


def test_multi_loop_shared_admission_and_cross_loop_cancellation_bound_executor_queue(
    identity_store, monkeypatch
):
    proxy_header_value = _synthetic_input("svc")
    monkeypatch.setattr(settings, "service_secret", proxy_header_value)

    real_hasher = profiles.PASSWORD_HASHER
    both_entered = threading.Event()
    release_first_wave = threading.Event()
    loop_a_cancelled_and_closed = threading.Event()
    count_lock = threading.Lock()
    active_count = 0
    peak_active = 0
    started_count = 0
    max_total_in_flight = 0
    max_queue_while_saturated = 0
    gate_first_wave = True

    class MultiLoopProbeHasher:
        def _run_gated(self):
            nonlocal active_count, peak_active, started_count
            nonlocal max_total_in_flight, max_queue_while_saturated
            with count_lock:
                started_count += 1
                active_count += 1
                peak_active = max(peak_active, active_count)
                queued_now = password_hasher.queued_password_hashes()
                max_total_in_flight = max(max_total_in_flight, active_count + queued_now)
                if active_count >= password_hasher.PASSWORD_HASHER_CONCURRENCY:
                    max_queue_while_saturated = max(max_queue_while_saturated, queued_now)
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

    monkeypatch.setattr(profiles, "PASSWORD_HASHER", MultiLoopProbeHasher())
    allow_loop_a_cancel = threading.Event()
    loop_a_errors: list[BaseException] = []

    def run_loop_a() -> None:
        async def loop_a_worker() -> None:
            task_1 = asyncio.create_task(
                profiles.authenticate_local_async("owner", OWNER_INPUT, "203.0.113.201")
            )
            task_2 = asyncio.create_task(
                profiles.authenticate_local_async("owner", WRONG_INPUT, "203.0.113.202")
            )
            assert await asyncio.to_thread(allow_loop_a_cancel.wait, 10.0)
            task_1.cancel()
            task_2.cancel()
            outcomes = await asyncio.gather(task_1, task_2, return_exceptions=True)
            assert all(isinstance(item, asyncio.CancelledError) for item in outcomes)

        try:
            asyncio.run(loop_a_worker())
        except BaseException as exc:  # pragma: no cover - surfaced in main thread
            loop_a_errors.append(exc)
        finally:
            loop_a_cancelled_and_closed.set()

    thread_a = threading.Thread(target=run_loop_a, name="test-argon2-loop-a")
    thread_a.start()
    try:
        assert both_entered.wait(timeout=5.0)
        assert password_hasher.active_password_hashes() == 2
        assert password_hasher.in_use_password_permits() == 2
        assert password_hasher.queued_password_hashes() == 0

        async def exercise_loop_b() -> None:
            nonlocal gate_first_wave

            # 1) Second event loop (loop_b) submits 2 concurrent HTTP logins while loop_a
            # holds both worker slots. Shared admission must reject both with 503 after the
            # wait budget instead of queuing 2 extra tasks in _PASSWORD_HASHER_EXECUTOR.
            monkeypatch.setattr(profiles, "PASSWORD_HASHER_WAIT_SECONDS", 0.06)
            transport = httpx.ASGITransport(app=app)
            base_headers = {"x-bookward-service": proxy_header_value}
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver", headers=base_headers
            ) as ac:
                resp_b1, resp_b2 = await asyncio.gather(
                    ac.post(
                        "/auth/login",
                        json=_login_payload("owner", OWNER_INPUT),
                        headers={"x-bookward-client-ip": "203.0.113.203"},
                    ),
                    ac.post(
                        "/auth/login",
                        json=_login_payload("owner", WRONG_INPUT),
                        headers={"x-bookward-client-ip": "203.0.113.204"},
                    ),
                )
                for resp in (resp_b1, resp_b2):
                    assert resp.status_code == 503
                    assert resp.headers["cache-control"] == "no-store"
                    assert resp.headers["retry-after"] == "1"

                assert started_count == 2
                assert password_hasher.active_password_hashes() == 2
                assert password_hasher.in_use_password_permits() == 2
                assert password_hasher.queued_password_hashes() == 0
                assert password_hasher.pending_password_waiters() == 0

                # 2) Cancel both admitted tasks on loop_a AND let loop_a close completely while
                # the 2 Argon2 worker threads are still executing.
                allow_loop_a_cancel.set()
                assert await asyncio.to_thread(loop_a_cancelled_and_closed.wait, 5.0)
                thread_a.join(timeout=5.0)
                assert not thread_a.is_alive()
                assert not loop_a_errors

                # Permits remain held while the cancelled hashes are still running in workers.
                assert password_hasher.active_password_hashes() == 2
                assert password_hasher.in_use_password_permits() == 2
                assert password_hasher.queued_password_hashes() == 0

                saturated_after_cancel = await asyncio.gather(
                    profiles.authenticate_local_async(
                        "owner", OWNER_INPUT, "203.0.113.205"
                    ),
                    profiles.authenticate_local_async(
                        "owner", WRONG_INPUT, "203.0.113.206"
                    ),
                    return_exceptions=True,
                )
                assert all(
                    isinstance(item, password_hasher.PasswordHasherBusyError)
                    for item in saturated_after_cancel
                )
                assert started_count == 2
                assert password_hasher.queued_password_hashes() == 0

                # 3) Queue a waiter on loop_b with a generous budget, then finish the in-flight
                # worker hashes; the worker completion callback must wake loop_b across loops.
                monkeypatch.setattr(profiles, "PASSWORD_HASHER_WAIT_SECONDS", 5.0)
                handoff_task = asyncio.create_task(
                    profiles.authenticate_local_async(
                        "owner", OWNER_INPUT, "203.0.113.207"
                    )
                )
                deadline = asyncio.get_running_loop().time() + 5.0
                while password_hasher.pending_password_waiters() < 1:
                    assert asyncio.get_running_loop().time() < deadline
                    await asyncio.sleep(0.005)
                assert password_hasher.queued_password_hashes() == 0

                gate_first_wave = False
                release_first_wave.set()

                authenticated = await handoff_task
                assert authenticated is not None
                assert authenticated["username"] == "owner"

                deadline = asyncio.get_running_loop().time() + 5.0
                while (
                    password_hasher.active_password_hashes() > 0
                    or password_hasher.in_use_password_permits() > 0
                ):
                    assert asyncio.get_running_loop().time() < deadline
                    await asyncio.sleep(0.005)

                # Both permits are restored and reusable from loop_b.
                ok_1, ok_2 = await asyncio.gather(
                    profiles.authenticate_local_async(
                        "owner", OWNER_INPUT, "203.0.113.208"
                    ),
                    profiles.authenticate_local_async(
                        "owner", WRONG_INPUT, "203.0.113.209"
                    ),
                )
                assert ok_1 is not None
                assert ok_2 is None

        asyncio.run(exercise_loop_b())
    finally:
        gate_first_wave = False
        allow_loop_a_cancel.set()
        release_first_wave.set()
        thread_a.join(timeout=5.0)

    assert not loop_a_errors
    assert peak_active == 2
    assert max_total_in_flight <= 2
    assert max_queue_while_saturated == 0
    assert password_hasher.in_use_password_permits() == 0
    assert password_hasher.pending_password_waiters() == 0
    assert password_hasher.queued_password_hashes() == 0
