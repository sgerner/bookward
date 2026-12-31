import importlib.util
from pathlib import Path
import sys
import tempfile
import time

import pytest


SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "community_smoke.py"
SPEC = importlib.util.spec_from_file_location("community_smoke", SCRIPT)
smoke = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(smoke)


IDLE_SERVICE_CODE = """
import os
import signal
import sys
import time

def _stop(signum, frame):
    print(f"received signal {signum}, pythonunbuffered={os.environ.get('PYTHONUNBUFFERED')}", flush=True)
    sys.exit(0)

signal.signal(signal.SIGTERM, _stop)
print(f"idle service booted pythonunbuffered={os.environ.get('PYTHONUNBUFFERED')}")
while True:
    time.sleep(0.05)
"""


MOCK_WEB_SERVER_CODE = """
from http.server import BaseHTTPRequestHandler, HTTPServer
import os
import signal
import sys
from urllib.parse import parse_qs

MODE = sys.argv[1]
PORT = int(os.environ["PORT"])
PROFILE_ID = "profile-smoke-1"
SESSION_COOKIE = "bookward_session=valid-session"


class SmokeHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        sys.stderr.write("web access: " + (fmt % args) + "\\n")
        sys.stderr.flush()

    def _has_session(self):
        cookie = self.headers.get("Cookie", "")
        return SESSION_COOKIE in cookie

    def _send(self, status, body="", headers=None, content_type="text/html; charset=utf-8"):
        payload = body.encode("utf-8")
        extra_headers = dict(headers or {})
        for key in list(extra_headers):
            if key.lower() == "content-type":
                content_type = extra_headers.pop(key)
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        for key, value in extra_headers.items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        if self.path == "/login":
            self._send(200, "<html><body>login</body></html>")
            return
        if MODE == "fail_root_500" and self.path == "/":
            print("Traceback: simulated SSR 500 on GET /", file=sys.stderr)
            self._send(500, "Internal Server Error")
            return
        if self.path == "/api/v1/recommendations":
            self._send(401, "Unauthorized")
            return
        if self.path == "/api/recommendations" or self.path.startswith("/api/recommendations?"):
            if not self._has_session():
                self._send(401, '{"detail":"Unauthorized"}', content_type="application/json")
                return
            self._send(200, '{"items":[]}', content_type="application/json")
            return
        if self.path in {"/", "/?view=sources", "/?view=settings", "/account", "/admin"}:
            if not self._has_session():
                self._send(303, "", {"Location": "/login"})
                return
            html = (
                "<html><body>"
                f'<form method="post"><input name="__profile_id" value="{PROFILE_ID}"></form>'
                "</body></html>"
            )
            self._send(200, html, {"Cache-Control": "private, no-store"})
            return
        self._send(404, "Not Found")

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        raw_bytes = self.rfile.read(length)
        if self.path == "/?/importGoodreadsCsv":
            import json
            limit_msg = "Goodreads CSV exports must be 10 MB or smaller (up to 20,000 books)."
            if length > 12_000_000:
                if self.headers.get("x-sveltekit-action") == "true":
                    self._send(
                        413,
                        json.dumps({"detail": limit_msg, "message": limit_msg}),
                        {"Content-Type": "application/json"},
                    )
                else:
                    self._send(413, f"<html><body>{limit_msg}</body></html>")
                return
            if length > 10_000_000 or b"oversized-10m.csv" in raw_bytes:
                self._send(
                    413,
                    json.dumps({"type": "failure", "status": 413, "data": limit_msg}),
                    {"Content-Type": "application/json"},
                )
                return
            if b"bad.csv" in raw_bytes:
                self._send(
                    400,
                    json.dumps({"type": "failure", "status": 400}),
                    {"Content-Type": "application/json"},
                )
                return
            self._send(
                200,
                json.dumps({"type": "success", "status": 200}),
                {"Content-Type": "application/json"},
            )
            return
        raw = raw_bytes.decode("utf-8")
        data = parse_qs(raw)
        origin_header = self.headers.get("Origin", "")
        if origin_header != f"http://127.0.0.1:{PORT}":
            self._send(
                403,
                '{"detail":"Request origin could not be verified","message":"Request origin could not be verified"}',
                {"Content-Type": "application/json"},
            )
            return
        if self.path in {"/login?/setup", "/login?/login"}:
            self._send(
                303,
                "",
                {
                    "Location": "/",
                    "Set-Cookie": f"{SESSION_COOKIE}; Path=/; HttpOnly",
                },
            )
            return
        if self.path == "/auth/logout":
            submitted = data.get("__profile_id", [""])[0]
            if submitted != PROFILE_ID:
                self._send(409, "Stale profile")
                return
            self._send(
                303,
                "",
                {
                    "Location": "/login",
                    "Set-Cookie": "bookward_session=; Path=/; Max-Age=0",
                },
            )
            return
        self._send(404, "Not Found")


server = HTTPServer(("127.0.0.1", PORT), SmokeHandler)


def _shutdown(signum, frame):
    print("web server shutting down cleanly")
    sys.exit(0)


signal.signal(signal.SIGTERM, _shutdown)
print(f"mock web listening on {PORT} mode={MODE}")
server.serve_forever()
"""


@pytest.fixture(autouse=True)
def _isolated_smoke_tmpdir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    isolated_tmp = tmp_path / "smoke-tmp"
    isolated_tmp.mkdir()
    for var in ("TMPDIR", "TEMP", "TMP"):
        monkeypatch.setenv(var, str(isolated_tmp))
    monkeypatch.setattr(tempfile, "tempdir", str(isolated_tmp))


def _smoke_temp_dirs() -> set[Path]:
    tmp_root = Path(tempfile.gettempdir())
    return set(tmp_root.glob("bookward-smoke-*"))


def test_startup_crash_reports_exited_service_and_dumps_logs(capsys, tmp_path):
    before_dirs = _smoke_temp_dirs()
    engine_ready = tmp_path / "engine.ready"
    engine_code = (
        "import os, pathlib, signal, sys, time\n"
        "signal.signal(signal.SIGTERM, lambda s, f: sys.exit(0))\n"
        "print(f'engine ready pythonunbuffered={os.environ.get(\"PYTHONUNBUFFERED\")}')\n"
        f"pathlib.Path({str(engine_ready)!r}).write_text('ok')\n"
        "while True:\n"
        "    time.sleep(0.05)\n"
    )
    web_crash_code = (
        "import pathlib, sys, time\n"
        f"ready = pathlib.Path({str(engine_ready)!r})\n"
        "deadline = time.monotonic() + 5\n"
        "while not ready.exists() and time.monotonic() < deadline:\n"
        "    time.sleep(0.01)\n"
        "print('web boot step 1')\n"
        "sys.stderr.write('Error: Cannot find module build/index.js\\n')\n"
        "sys.exit(3)\n"
    )

    with pytest.raises(RuntimeError, match=r"web.*3") as exc_info:
        smoke.main(
            engine_cmd=[sys.executable, "-c", engine_code],
            web_cmd=[sys.executable, "-c", web_crash_code],
        )

    assert "before startup" in str(exc_info.value).lower()
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "=== smoke log: engine (pre-stop: running, returncode: 0) ===" in captured.err
    assert "engine ready pythonunbuffered=1" in captured.err
    assert "=== smoke log: web (pre-stop: exited (3), returncode: 3) ===" in captured.err
    assert "web boot step 1" in captured.err
    assert "Error: Cannot find module build/index.js" in captured.err
    assert _smoke_temp_dirs() == before_dirs


def test_second_popen_failure_stops_first_service_and_dumps_its_log(capsys, tmp_path):
    before_dirs = _smoke_temp_dirs()
    engine_ready = tmp_path / "engine-first.ready"
    engine_code = (
        "import os, pathlib, signal, sys, time\n"
        "signal.signal(signal.SIGTERM, lambda s, f: sys.exit(0))\n"
        "print(f'first service alive pythonunbuffered={os.environ.get(\"PYTHONUNBUFFERED\")}')\n"
        f"pathlib.Path({str(engine_ready)!r}).write_text('ok')\n"
        "while True:\n"
        "    time.sleep(0.05)\n"
    )

    def missing_web_cmd(_engine_port, _web_port):
        deadline = time.monotonic() + 5
        while not engine_ready.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        return ["/definitely-missing-bookward-smoke-binary"]

    with pytest.raises(FileNotFoundError):
        smoke.main(
            engine_cmd=[sys.executable, "-c", engine_code],
            web_cmd=missing_web_cmd,
        )

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "=== smoke log: engine (pre-stop: running, returncode: 0) ===" in captured.err
    assert "first service alive pythonunbuffered=1" in captured.err
    assert "=== smoke log: web" not in captured.err
    assert _smoke_temp_dirs() == before_dirs


def test_readiness_timeout_stops_both_services_and_prints_diagnostics(capsys):
    before_dirs = _smoke_temp_dirs()
    web_hang_code = (
        "import signal, sys, time\n"
        "signal.signal(signal.SIGTERM, lambda s, f: sys.exit(0))\n"
        "print('web bound wrong port or still starting')\n"
        "while True:\n"
        "    time.sleep(0.05)\n"
    )

    with pytest.raises(RuntimeError, match="Smoke-test services did not become ready"):
        smoke.main(
            engine_cmd=[sys.executable, "-c", IDLE_SERVICE_CODE],
            web_cmd=[sys.executable, "-c", web_hang_code],
            # Allow both interpreters to boot and log on a loaded CI runner.
            ready_attempts=30,
            ready_interval=0.1,
        )

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.count("pre-stop: running") == 2
    assert "returncode: 0" in captured.err
    assert "idle service booted pythonunbuffered=1" in captured.err
    assert "web bound wrong port or still starting" in captured.err
    assert _smoke_temp_dirs() == before_dirs


def test_http_assertion_failure_flushes_and_dumps_running_service_logs(capsys):
    before_dirs = _smoke_temp_dirs()

    with pytest.raises(AssertionError):
        smoke.main(
            engine_cmd=[sys.executable, "-c", IDLE_SERVICE_CODE],
            web_cmd=[sys.executable, "-c", MOCK_WEB_SERVER_CODE, "fail_root_500"],
        )

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Traceback: simulated SSR 500 on GET /" in captured.err
    assert "web server shutting down cleanly" in captured.err
    assert "idle service booted pythonunbuffered=1" in captured.err
    assert captured.err.count("pre-stop: running") == 2
    assert _smoke_temp_dirs() == before_dirs


def test_log_output_truncates_to_last_200_lines_and_replaces_invalid_utf8(capsys):
    spam_and_crash_code = (
        "import sys\n"
        "sys.stdout.buffer.write(b'bad-bytes:\\xff\\xfe\\n')\n"
        "for i in range(1, 251):\n"
        "    print(f'spam-line-{i:03d}')\n"
        "sys.stdout.flush()\n"
        "sys.exit(2)\n"
    )

    with pytest.raises(RuntimeError, match=r"web.*2"):
        smoke.main(
            engine_cmd=[sys.executable, "-c", IDLE_SERVICE_CODE],
            web_cmd=[sys.executable, "-c", spam_and_crash_code],
        )

    captured = capsys.readouterr()
    assert "spam-line-050" not in captured.err
    assert "bad-bytes:" not in captured.err
    assert "spam-line-051" in captured.err
    assert "spam-line-250" in captured.err
    spam_lines = [
        line for line in captured.err.splitlines() if line.startswith("spam-line-")
    ]
    assert len(spam_lines) == 200

    # Also verify invalid UTF-8 within the last 200 lines is decoded with replacement.
    bad_utf8_code = (
        "import sys\n"
        "sys.stderr.buffer.write(b'invalid-utf8-tail:\\xff\\xfe-end\\n')\n"
        "sys.stderr.flush()\n"
        "sys.exit(4)\n"
    )
    with pytest.raises(RuntimeError, match=r"engine.*4"):
        smoke.main(
            engine_cmd=[sys.executable, "-c", bad_utf8_code],
            web_cmd=[sys.executable, "-c", IDLE_SERVICE_CODE],
        )

    captured_utf8 = capsys.readouterr()
    assert "invalid-utf8-tail:\ufffd\ufffd-end" in captured_utf8.err


def test_passing_run_keeps_stderr_silent_and_cleans_up_tempdir(capsys):
    before_dirs = _smoke_temp_dirs()

    smoke.main(
        engine_cmd=[sys.executable, "-c", IDLE_SERVICE_CODE],
        web_cmd=[sys.executable, "-c", MOCK_WEB_SERVER_CODE, "pass"],
    )

    captured = capsys.readouterr()
    assert captured.out.strip() == (
        "PASS: setup, sign-in/out, authenticated views, SSR form bindings, "
        "stale-profile guard, CSV uploads, API authentication"
    )
    assert captured.err == ""
    assert _smoke_temp_dirs() == before_dirs


def test_local_services_run_in_isolated_tempdir_cwd(tmp_path):
    cwd_record = tmp_path / "service-cwd.txt"
    record_cwd_code = (
        "import os, pathlib\n"
        f"pathlib.Path({str(cwd_record)!r}).write_text(os.getcwd())\n"
    ) + IDLE_SERVICE_CODE

    smoke.main(
        engine_cmd=[sys.executable, "-c", record_cwd_code],
        web_cmd=[sys.executable, "-c", MOCK_WEB_SERVER_CODE, "pass"],
    )

    recorded = Path(cwd_record.read_text(encoding="utf-8")).resolve()
    repo_root = SCRIPT.parents[1].resolve()
    assert recorded != repo_root
    assert recorded.name.startswith("bookward-smoke-")


def test_parse_smoke_url_and_external_url_mode(monkeypatch, capsys):
    assert smoke.parse_smoke_url(" http://127.0.0.1:3000/ ") == (
        "http://127.0.0.1:3000",
        "http://127.0.0.1:3000",
    )
    with pytest.raises(ValueError, match="BOOKWARD_SMOKE_URL"):
        smoke.parse_smoke_url("not-a-url")

    import subprocess

    port = smoke.free_port()
    env = dict(__import__("os").environ, PORT=str(port), PYTHONUNBUFFERED="1")
    proc = subprocess.Popen([sys.executable, "-c", MOCK_WEB_SERVER_CODE, "pass"], env=env)
    try:
        monkeypatch.setenv("BOOKWARD_SMOKE_URL", f"http://127.0.0.1:{port}")
        smoke.main()
    finally:
        proc.terminate()
        proc.wait(timeout=10)

    captured = capsys.readouterr()
    assert "PASS: setup, sign-in/out" in captured.out


def test_find_unlock_account_id_parses_rendered_admin_html():
    admin_html = """
    <html><body>
      <form method="POST" action="?/create">
        <input type="hidden" name="__profile_id" value="prof-1" />
        <button type="submit">Create profile</button>
      </form>
      <article>
        <h3>Temp Reader</h3>
        <form method="POST" action="?/unlock">
          <input type="hidden" name="__profile_id" value="prof-1" />
          <input type="hidden" name="account_id" value="acct-temp-99" />
          <button type="submit" aria-label="Unlock account Temp Reader">Unlock</button>
        </form>
      </article>
      <article>
        <h3>smoke-reader</h3>
        <span class="badge">Rate-limited (1 source)</span>
        <form method="POST" action="?/unlock">
          <input type="hidden" name="__profile_id" value="prof-1" />
          <input type="hidden" name="account_id" value="acct-smoke-42" />
          <button type="submit" aria-label="Unlock account smoke-reader">Unlock</button>
        </form>
      </article>
    </body></html>
    """
    assert smoke._find_unlock_account_id(admin_html, "smoke-reader") == "acct-smoke-42"
    assert smoke._find_unlock_account_id(admin_html, "Temp Reader") == "acct-temp-99"
    with pytest.raises(AssertionError, match="Missing unlock form"):
        smoke._find_unlock_account_id(admin_html, "nonexistent")


def test_env_flag_parses_bookward_smoke_full_stack(monkeypatch):
    monkeypatch.delenv("BOOKWARD_SMOKE_FULL_STACK", raising=False)
    assert smoke._env_flag("BOOKWARD_SMOKE_FULL_STACK") is False
    for raw in ("", "0", "false", "FALSE", "no", "off"):
        monkeypatch.setenv("BOOKWARD_SMOKE_FULL_STACK", raw)
        assert smoke._env_flag("BOOKWARD_SMOKE_FULL_STACK") is False
    for raw in ("1", "true", "TRUE", "yes", "on", " 1 "):
        monkeypatch.setenv("BOOKWARD_SMOKE_FULL_STACK", raw)
        assert smoke._env_flag("BOOKWARD_SMOKE_FULL_STACK") is True
    monkeypatch.setenv("BOOKWARD_SMOKE_FULL_STACK", "invalid")
    with pytest.raises(ValueError, match="BOOKWARD_SMOKE_FULL_STACK"):
        smoke._env_flag("BOOKWARD_SMOKE_FULL_STACK")


def test_external_url_full_stack_mode_runs_all_69_requests_without_engine_port(monkeypatch, capsys):
    from urllib.parse import parse_qs
    import httpx

    origin = "http://127.0.0.1:3000"
    accounts: dict[str, dict] = {}
    sessions: dict[str, str] = {}
    failed_buckets: dict[tuple[str, str], int] = {}
    recorded_requests: list[tuple[str, str]] = []
    real_client = httpx.Client

    def client_ip(request: httpx.Request) -> str:
        xff = request.headers.get("x-forwarded-for", "").strip()
        if not xff:
            return "127.0.0.1"
        return [part.strip() for part in xff.split(",") if part.strip()][-1]

    def session_username(request: httpx.Request) -> str | None:
        raw_cookie = request.headers.get("cookie", "")
        for chunk in raw_cookie.split(";"):
            name, _, val = chunk.strip().partition("=")
            if name == "bookward_session" and val in sessions:
                return sessions[val]
        return None

    def render_page(profile_id: str, extra: str = "") -> httpx.Response:
        body = (
            "<html><body>"
            f'<form method="post"><input type="hidden" name="__profile_id" value="{profile_id}" /></form>'
            f"{extra}</body></html>"
        )
        return httpx.Response(
            200,
            text=body,
            headers={"content-type": "text/html; charset=utf-8", "cache-control": "private, no-store"},
        )

    def render_admin(profile_id: str) -> httpx.Response:
        rows = []
        for username, acct in accounts.items():
            label = acct["display_name"] or username
            locked = sum(
                1 for (u, _ip), count in failed_buckets.items() if u == username and count >= 10
            )
            badge = "<span>Rate-limited</span>" if locked else ""
            rows.append(
                f"<article><h3>{label}</h3>{badge}"
                '<form method="POST" action="?/unlock">'
                f'<input type="hidden" name="__profile_id" value="{profile_id}" />'
                f'<input type="hidden" name="account_id" value="{acct["id"]}" />'
                f'<button type="submit" aria-label="Unlock account {label}">Unlock</button>'
                "</form></article>"
            )
        return render_page(profile_id, "".join(rows))

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.raw_path.decode("ascii")
        recorded_requests.append((request.method, path))
        user = session_username(request)
        acct = accounts.get(user) if user else None

        if request.method == "GET":
            if path == "/login":
                return httpx.Response(200, text="<html><body>login</body></html>")
            if path == "/api/v1/recommendations":
                return httpx.Response(401, text="Unauthorized")
            if path.startswith("/api/recommendations"):
                if not acct:
                    return httpx.Response(401, json={"detail": "Unauthorized"})
                return httpx.Response(200, json={"items": []})
            if not acct:
                return httpx.Response(303, headers={"location": "/login"})
            if acct["must_change"] and not path.startswith("/account"):
                return httpx.Response(303, headers={"location": "/account?force_password_change=1"})
            if path == "/admin":
                return render_admin(acct["profile_id"])
            if path in {"/", "/?view=sources", "/?view=settings", "/account", "/account?force_password_change=1"}:
                return render_page(acct["profile_id"])
            return httpx.Response(404, text="Not Found")

        raw_body = request.content
        if path == "/?/importGoodreadsCsv":
            limit_msg = "Goodreads CSV exports must be 10 MB or smaller (up to 20,000 books)."
            if len(raw_body) > 12_000_000:
                if request.headers.get("x-sveltekit-action") == "true":
                    return httpx.Response(413, json={"detail": limit_msg, "message": limit_msg})
                return httpx.Response(
                    413,
                    text=f"<html><body>{limit_msg}</body></html>",
                    headers={"content-type": "text/html; charset=utf-8"},
                )
            if len(raw_body) > 10_000_000 or b"oversized-10m.csv" in raw_body:
                return httpx.Response(413, json={"type": "failure", "status": 413, "data": limit_msg})
            if b"bad.csv" in raw_body:
                return httpx.Response(400, json={"type": "failure", "status": 400})
            return httpx.Response(200, json={"type": "success", "status": 200})

        if request.headers.get("origin") != origin:
            return httpx.Response(403, json={"detail": "Bad origin", "message": "Bad origin"})

        form = {k: v[0] for k, v in parse_qs(raw_body.decode("utf-8")).items()}
        if path == "/login?/setup":
            username = form["username"]
            accounts[username] = {
                "id": "acct-admin-1",
                "profile_id": "prof-admin-1",
                "display_name": username,
                "secret": form["password"],
                "must_change": False,
            }
            sessions["tok-admin"] = username
            return httpx.Response(
                303,
                headers={"location": "/", "set-cookie": "bookward_session=tok-admin; Path=/; HttpOnly"},
            )

        if path == "/login?/login":
            username = form["username"]
            bucket = (username, client_ip(request))
            if failed_buckets.get(bucket, 0) >= 10:
                return httpx.Response(
                    429,
                    text="Too many sign-in attempts from this address.",
                    headers={"retry-after": "900"},
                )
            target = accounts.get(username)
            if not target or form["password"] != target["secret"]:
                failed_buckets[bucket] = failed_buckets.get(bucket, 0) + 1
                return httpx.Response(401, text="Username or password is incorrect.")
            failed_buckets.pop(bucket, None)
            tok = f"tok-{username}-{len(sessions)}"
            sessions[tok] = username
            login_location = "/account?force_password_change=1" if target["must_change"] else "/"
            return httpx.Response(
                303,
                headers={
                    "location": login_location,
                    "set-cookie": f"bookward_session={tok}; Path=/; HttpOnly",
                },
            )

        if not acct:
            return httpx.Response(303, headers={"location": "/login"})
        if form.get("__profile_id") != acct["profile_id"]:
            return httpx.Response(409, text="Stale profile")

        if path == "/auth/logout":
            return httpx.Response(
                303,
                headers={"location": "/login", "set-cookie": "bookward_session=; Path=/; Max-Age=0"},
            )
        if path == "/admin?/create":
            username = form["username"]
            accounts[username] = {
                "id": "acct-reader-2",
                "profile_id": "prof-reader-2",
                "display_name": form.get("display_name", username),
                "secret": form["password"],
                "must_change": True,
            }
            return render_admin(acct["profile_id"])
        if path == "/admin?/unlock":
            target_id = form["account_id"]
            unlocked_user = next(u for u, a in accounts.items() if a["id"] == target_id)
            assert unlocked_user == "smoke-reader"
            for key in [key for key in failed_buckets if key[0] == unlocked_user]:
                del failed_buckets[key]
            return render_admin(acct["profile_id"])
        if path == "/account?/changePassword":
            assert form["current_password"] == acct["secret"]
            was_forced = acct["must_change"]
            acct["secret"] = form["new_password"]
            acct["must_change"] = False
            if was_forced:
                return httpx.Response(303, headers={"location": form.get("next") or "/"})
            return render_page(acct["profile_id"], "<p>Password updated.</p>")

        return httpx.Response(404, text="Not Found")

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(
        smoke.httpx,
        "Client",
        lambda *args, **kwargs: real_client(*args, transport=transport, **kwargs),
    )
    monkeypatch.setenv("BOOKWARD_SMOKE_URL", origin)
    monkeypatch.setenv("BOOKWARD_SMOKE_FULL_STACK", "1")

    smoke.main()

    assert len(recorded_requests) == 69
    captured = capsys.readouterr()
    assert captured.out.strip() == (
        "PASS: setup, sign-in/out, multi-IP isolation, HTTP 429 alerts, "
        "forced password rotation under lockout, admin unlock, SSR form bindings, "
        "CSV uploads, API authentication"
    )
    assert captured.err == ""


def test_smoke_runner_and_ci_container_disable_background_loops(tmp_path):
    env_record = tmp_path / "service-env.txt"
    record_env_code = (
        "import os, pathlib\n"
        f"pathlib.Path({str(env_record)!r}).write_text("
        "os.environ.get('AFTERWORD_ENABLE_BACKGROUND_LOOPS', '<unset>'))\n"
    ) + IDLE_SERVICE_CODE

    smoke.main(
        engine_cmd=[sys.executable, "-c", record_env_code],
        web_cmd=[sys.executable, "-c", MOCK_WEB_SERVER_CODE, "pass"],
    )

    assert env_record.read_text(encoding="utf-8") == "false"

    ci_workflow = (SCRIPT.parents[1] / ".github" / "workflows" / "ci.yml").read_text(
        encoding="utf-8"
    )
    assert "-e AFTERWORD_ENABLE_BACKGROUND_LOOPS=false \\" in ci_workflow
