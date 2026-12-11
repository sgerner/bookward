# AGENTS.md

Guidelines for coding agents working in the Bookward repository.

## Repository overview

- `src/`: SvelteKit web application (Node 24, TypeScript, Svelte 5), server form actions, and Vitest specs (`src/**/*.{test,spec}.{js,ts}`, routed across `server`, `runes` for `*.svelte.{test,spec}.{js,ts}`, and serialized `chromium` / `chromium-runes` for `*.browser.{test,spec}.{js,ts}`, `*.browser.svelte.{test,spec}.{js,ts}`, and `CHROMIUM_SPEC_FILES` exceptions).
- `engine/`: Python 3.12 FastAPI ingestion, scoring, SQLite, and recommendation engine (`engine/afterword_engine/`) with pytest tests (`engine/tests/`).
- `scripts/community_smoke.py`: End-to-end integration smoke test using isolated temporary storage.
- `scripts/reflow_overlay_audit.py`: Headless Chromium Playwright audit for 320x256 WCAG 1.4.10 reflow, top-layer `<dialog>` / `Popover` overlays, and legacy top-layer fallbacks.
- `Dockerfile` and `engine/Dockerfile`: multi-stage container definitions used by Compose and CI.

## Local verification checks

Run the same local checks enforced by `.github/workflows/ci.yml` before opening a pull request:

~~~bash
# Frontend (npm test requires headless Chrome or Chromium; set CHROME_BIN=/path/to/chrome to override.
# vite.config.ts routes specs across server, runes, chromium, and chromium-runes by filename suffix
# and CHROMIUM_SPEC_FILES exceptions; run targeted specs with:
# npx vitest run --project <server|runes|chromium|chromium-runes> <spec>
# Targeted local runs leave BOOKWARD_VITEST_CACHE_MANIFEST unset so unrelated cached Vitest
# bundles stay warm; CI sets it during full npm test runs and prunes unreferenced entries afterward.)
npm ci
npm run check
npm run build
BOOKWARD_REQUIRE_CLIENT_MANIFEST=1 npm test

# Engine
uv sync --project engine --extra dev --locked
uv run --project engine python -c 'import pathlib, tomllib; d = tomllib.loads(pathlib.Path("engine/pyproject.toml").read_text(encoding="utf-8")); req, grp = d["build-system"]["requires"], d["dependency-groups"]["build"]; assert req == grp, f"build-system.requires ({req}) != dependency-groups.build ({grp})"'
uv run --project engine ruff check --config engine/pyproject.toml engine/afterword_engine engine/scripts engine/tests scripts
uv run --project engine pytest -q -n auto --dist worksteal engine/tests
uv run --project engine python -m compileall -q engine/afterword_engine engine/scripts engine/tests scripts
uv run --project engine mypy --config-file engine/pyproject.toml engine/afterword_engine
uv run --project engine python -m afterword_engine.auth_admin --help >/dev/null
uv run --project engine python - <<'PY'
import os, subprocess, sys, tempfile, uuid

with tempfile.TemporaryDirectory() as tmp:
    db_path = os.path.join(tmp, "data", "afterword.db")
    backup_dir = os.path.join(tmp, "backups")
    env = {k: v for k, v in os.environ.items() if k != "AFTERWORD_SECRET_KEY"}
    env["AFTERWORD_DB"] = db_path
    env["AFTERWORD_BACKUP_DIR"] = backup_dir
    os.environ.pop("AFTERWORD_SECRET_KEY", None)
    os.environ["AFTERWORD_DB"] = db_path
    os.environ["AFTERWORD_BACKUP_DIR"] = backup_dir

    empty = subprocess.run(
        [sys.executable, "-m", "afterword_engine.auth_admin", "list"],
        env=env, capture_output=True, text=True, check=True,
    )
    assert "No identity-registry snapshots found." in empty.stdout, empty.stdout

    from afterword_engine import backups, profiles

    profiles.initialize_auth()
    admin = profiles.create_first_admin("cli-admin", f"cred-{uuid.uuid4().hex}")
    session_id, _ = profiles.create_session(admin["id"])
    issued_tok = profiles.create_profile_api_token(admin["profile_id"], "cli-smoke")["token"]
    snapshot = backups.create_auth_backup()
    later = profiles.create_account("cli-later", f"cred-{uuid.uuid4().hex}")

    listed = subprocess.run(
        [sys.executable, "-m", "afterword_engine.auth_admin", "list"],
        env=env, capture_output=True, text=True, check=True,
    )
    assert f"{snapshot['id']}\t" in listed.stdout and "bytes" in listed.stdout, listed.stdout

    unconfirmed = subprocess.run(
        [sys.executable, "-m", "afterword_engine.auth_admin", "restore", snapshot["id"]],
        env=env, capture_output=True, text=True,
    )
    assert unconfirmed.returncode != 0, unconfirmed
    assert "--confirm" in unconfirmed.stderr, unconfirmed.stderr
    assert profiles.account_by_id(later["id"]) is not None

    restored = subprocess.run(
        [sys.executable, "-m", "afterword_engine.auth_admin", "restore", snapshot["id"], "--confirm"],
        env=env, capture_output=True, text=True, check=True,
    )
    assert "Identity registry restored." in restored.stdout, restored.stdout
    assert profiles.account_by_id(later["id"]) is None
    assert profiles.resolve_session(session_id) is None
    assert profiles.authenticate_api_token(issued_tok) is None
PY
uv run --project engine python - <<'PY'
import ast, contextlib, importlib, io, pathlib, runpy, sys

engine_dir = pathlib.Path("engine").resolve()
engine_scripts_dir = (engine_dir / "scripts").resolve()
root_scripts_dir = pathlib.Path("scripts").resolve()
for entry in (str(root_scripts_dir), str(engine_scripts_dir), str(engine_dir)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

engine_script_paths = sorted(engine_scripts_dir.glob("*.py"))
root_script_paths = sorted(root_scripts_dir.glob("*.py"))
assert len(engine_script_paths) >= 24, f"Expected >= 24 engine scripts, found {len(engine_script_paths)}"
assert len(root_script_paths) >= 2, f"Expected >= 2 root scripts, found {len(root_script_paths)}"

script_paths = [*engine_script_paths, *root_script_paths]
stems = [path.stem for path in script_paths]
assert len(stems) == len(set(stems)), f"Duplicate script stems across script directories: {stems}"

argparse_scripts = []
for path in script_paths:
    importlib.import_module(path.stem)
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    uses_argparse = any(
        isinstance(node, ast.Call)
        and (
            (isinstance(node.func, ast.Attribute) and node.func.attr == "ArgumentParser")
            or (isinstance(node.func, ast.Name) and node.func.id == "ArgumentParser")
        )
        for node in ast.walk(tree)
    )
    if uses_argparse:
        argparse_scripts.append(path)

for expected_script in (
    "refresh_embedding_representation_private_aggregate.py",
    "community_smoke.py",
    "reflow_overlay_audit.py",
):
    assert any(
        path.name == expected_script for path in argparse_scripts
    ), f"Expected {expected_script} in argparse scripts"

saved_argv = sys.argv[:]
try:
    for path in argparse_scripts:
        buffer = io.StringIO()
        sys.argv = [str(path), "--help"]
        try:
            with contextlib.redirect_stdout(buffer):
                runpy.run_path(str(path), run_name="__main__")
        except SystemExit as exc:
            assert exc.code in (0, None), f"{path.name} --help exited with {exc.code}"
        else:
            raise AssertionError(f"{path.name} --help did not exit")
        assert "usage:" in buffer.getvalue().lower(), f"{path.name} --help missing usage"
finally:
    sys.argv = saved_argv

assert "playwright" not in sys.modules, "Offline script verification must not import playwright"
PY

# First-run web/engine integration (requires npm run build)
uv run --project engine python scripts/community_smoke.py

# Browser reflow & top-layer overlay audit (requires npm run build and headless Chrome or Chromium;
# set CHROME_BIN=/path/to/chrome to override)
uv run --project scripts/reflow-audit --locked python scripts/reflow_overlay_audit.py

# Container validation and disposable full-stack proxy/lockout smoke check
# (omit BOOKWARD_SMOKE_FULL_STACK=1 for lightweight external/mock smoke checks)
docker compose --profile ollama -f compose.yaml config --quiet
docker compose --profile ollama -f compose.yaml -f compose.gpu.yaml config --quiet
SMOKE_PORT="${SMOKE_PORT:-13000}"
BIND_ADDRESS=127.0.0.1 HOST_PORT="$SMOKE_PORT" \
  ORIGIN="http://127.0.0.1:$SMOKE_PORT" \
  AFTERWORD_PUBLIC_URL="http://127.0.0.1:$SMOKE_PORT" \
  PROTOCOL_HEADER= HOST_HEADER= \
  ADDRESS_HEADER=x-forwarded-for XFF_DEPTH=1 \
  OIDC_AUTO_LOGIN=false AFTERWORD_AUTH_PASSWORD= OIDC_ISSUER= \
  EMBEDDING_BACKEND=local EMBEDDING_MODEL=hashing-768 \
  BACKUP_INTERVAL_HOURS=0 SOURCE_SYNC_INTERVAL_HOURS=0 \
  ENGINE_SERVICE_SECRET="$(openssl rand -hex 32)" \
  docker compose --env-file /dev/null -p bookward-smoke up --build -d --wait
BOOKWARD_SMOKE_URL="http://127.0.0.1:$SMOKE_PORT" BOOKWARD_SMOKE_FULL_STACK=1 \
  uv run --project engine python scripts/community_smoke.py
test "$(docker compose --env-file /dev/null -p bookward-smoke logs engine 2>&1 | grep -c 'Rate-limited login password verification')" -eq 2
docker compose --env-file /dev/null -p bookward-smoke down -v
~~~

## Frontend checks and accessibility

- `npm run check` fails on TypeScript errors and Svelte compiler, accessibility (`a11y_*`), or CSS (`css_*`) warnings. This matches CI and the web Docker build.
- `npm run check:watch` omits `--fail-on-warnings` for interactive edits. Run the strict check before finishing changes.
- Fix warnings at their source. Keep controls keyboard reachable, label inputs, preserve visible focus, and respect `prefers-reduced-motion`. For a necessary exception, use a narrowly scoped `<!-- svelte-ignore ... -->` on the specific element.

## Engine dependencies and lockfiles

`engine/uv.lock` is the single canonical Python lockfile. `engine/pyproject.toml` sets `[tool.uv]` `required-version = "~=0.13.0"` to bound compatible `uv` CLI releases, while `.github/workflows/ci.yml` (`astral-sh/setup-uv`) and `engine/Dockerfile` (`ghcr.io/astral-sh/uv`) share an exact `0.13.10` `uv` pin. `engine/Dockerfile` exports SHA-256 hashes from `engine/uv.lock` in an isolated stage, installs build and runtime packages with `pip install --require-hashes --only-binary=:all:`, builds the `bookward-engine` wheel offline (`--no-build-isolation --no-index`), and installs `/wheels` offline with `--no-index --only-binary=:all:`.

When modifying `engine/pyproject.toml`, `uv` tooling, or updating Python dependencies:

1. Keep `[build-system].requires` and `[dependency-groups].build` identical and version-pinned.
2. Refresh `engine/uv.lock` with `uv lock --project engine`; CI syncs with `--locked` and fails if the manifest and lockfile drift.
3. Keep the `0.13.10` `uv` pin aligned across `.github/workflows/ci.yml` (`astral-sh/setup-uv` with `require-checksums: true`, supplying `checksum` when the pinned `uv` release is newer than `setup-uv`'s bundled table) and `engine/Dockerfile`, and compatible with `[tool.uv]` `required-version` (`~=0.13.0`).
4. Ensure every runtime and `build`-group package in `engine/uv.lock` provides compatible CPython 3.12 glibc `linux_aarch64` and `linux_x86_64` binary wheels with `sha256` hashes; `engine/tests/test_release_workflow.py` verifies this offline under `uv run --project engine pytest -q -n auto --dist worksteal engine/tests` both locally and in `.github/workflows/ci.yml`.

## Hygiene and security

- Never commit `.env` files, SQLite database files (`*.db*`, `*.sqlite*`), API keys, webhook URLs, credentials, or `secret.key` files.

## Offline engine test harness and background loops

### `AFTERWORD_ENABLE_BACKGROUND_LOOPS` (`settings.enable_background_loops`)

- `Settings.enable_background_loops` in `engine/afterword_engine/config.py` defaults to `True` (`AFTERWORD_ENABLE_BACKGROUND_LOOPS=true`) so production deployments, Docker containers, and `scripts/community_smoke.py` start `worker_loop`, periodic schedulers (`source_scheduler_loop`, `digest_scheduler_loop`, `goodreads_rss_scheduler_loop`, `backup_scheduler_loop`), and startup catalog backfill jobs automatically.
- Synchronous startup initialization in `afterword_engine.main:lifespan` — auth registry setup, interrupted restore recovery, legacy and per-profile SQLite initialization, and legacy API token migration — always runs regardless of `enable_background_loops`.
- When `settings.enable_background_loops` is `False`, `lifespan` skips creating worker/scheduler tasks, skips queuing startup backfill jobs, and skips awaiting background tasks on shutdown.

### Default fixtures in `engine/tests/conftest.py`

Every engine test runs with five autouse fixtures applied before test bodies:

1. `isolate_database_paths`: removes `AFTERWORD_DB` and `AFTERWORD_BACKUP_DIR` from `os.environ` and points `settings.db` to `str(tmp_path / "afterword.db")` and `settings.backup_dir` to `""` inside `pytest.MonkeyPatch.context()`, so every test starts with a unique writable SQLite path, default backups resolve under `tmp_path / "backups"`, `Settings()` defaults remain unchanged, and direct `settings.db` / `settings.backup_dir` mutations revert on teardown.
2. `disable_background_loops`: sets `settings.enable_background_loops = False` so `TestClient(app)` initializes schemas without spawning background catalog workers.
3. `fast_kdf_defaults`: replaces `profiles.PASSWORD_HASHER` (`time_cost=1, memory_cost=1024, parallelism=1`), `profiles.DUMMY_PASSWORD_HASH` (precomputed once per worker process), and `api_tokens.TOKEN_HASH_ITERATIONS` (`1_000`) with lightweight test work factors while flushing `profiles._VERIFIED_TOKEN_DIGESTS` before and after each test.
4. `no_real_rate_limit_wait`: stubs `covers._openlibrary_rate_sleep` as a no-op so catalog tests never sleep on the 1-request/sec Open Library rate budget.
5. `block_non_loopback_sockets`: blocks non-loopback TCP/UDP socket connections (`socket`, `asyncio`, `anyio`, `httpcore`) and raises `ExternalSocketBlockedError` immediately on unmocked external traffic. Loopback addresses (`127.0.0.1`, `::1`, `localhost`), Unix domain sockets (`AF_UNIX`), FastAPI `TestClient` ASGI transports, `httpx.MockTransport`, and `respx` mocks are allowed.

### Per-test overrides

- **Override database or backup paths**: use `monkeypatch.setattr(settings, "db", ...)` or `monkeypatch.setattr(settings, "backup_dir", ...)` when a test needs custom paths or multiple SQLite files; `monkeypatch.undo()` reverts overrides back to the autouse `tmp_path` baseline, and `Settings()` still reads production defaults unless overridden via `monkeypatch.setenv`.
- **Enable background loops**: set `monkeypatch.setattr(settings, "enable_background_loops", True)` before entering `TestClient(app)`, and mock any outbound HTTP calls or worker handlers.
- **Verify production KDF parameters**: decorate tests with `@pytest.mark.production_kdf` to keep unpatched `Argon2id` (`time_cost=3, memory_cost=65536, parallelism=2`) and `PBKDF2` (`600,000` iterations) defaults active, or request the `restore_production_kdf` fixture and call `restore_production_kdf()` mid-test to restore production work factors and flush `profiles._VERIFIED_TOKEN_DIGESTS`.
- **Test rate-limit timing**: override `monkeypatch.setattr(covers, "_openlibrary_rate_sleep", fake_sleep)` and `covers._openlibrary_rate_clock` inside the test body.
- **Mock external catalogs**: decorate tests with `@respx.mock` or pass `httpx.MockTransport`. When testing `audit_candidates(only_pending=False)` without mocked catalog routes, clear or skip seeded demo rows (`initialize(seed_demo=False)` or `DELETE FROM candidates`) so curated demo entries do not trigger catalog lookups.
