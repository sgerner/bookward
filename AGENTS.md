# Bookward

- Web (`src/`) uses Node 24, SvelteKit, Svelte 5 and TypeScript. Run focused Vitest projects (server, runes or serialized Chromium variants). Run browser tests with `TZ=UTC` for date assertions. Set `CHROME_BIN` if needed.
- Engine (`engine/afterword_engine/`) uses Python 3.12, FastAPI and SQLite. Run `uv run --project engine pytest`. Tests isolate storage, disable background loops, reduce KDF cost, skip rate-limit waits and block external sockets. Read [fixtures and overrides](docs/agent-verification.md#offline-engine-test-harness-and-background-loops) before changing these behaviors or testing catalogs.
- Before a PR, run the [CI checks](.github/workflows/ci.yml) in [agent verification](docs/agent-verification.md), including smoke and reflow checks. Full-stack and container checks require Docker.
- Finish with strict `npm run check` even if using `npm run check:watch`. Fix type errors and Svelte, accessibility and CSS warnings at source. Limit necessary `svelte-ignore` exceptions to individual elements.
- Label inputs, preserve visible keyboard focus and reachability, and respect `prefers-reduced-motion`.

## Engine dependencies and lockfiles

`engine/uv.lock` is the single canonical Python lockfile. `engine/pyproject.toml` sets `[tool.uv]` `required-version = "~=0.13.0"` to bound compatible `uv` CLI releases, while `.github/workflows/ci.yml` (`astral-sh/setup-uv`) and `engine/Dockerfile` (`ghcr.io/astral-sh/uv`) share an exact `0.13.10` `uv` pin. `engine/Dockerfile` exports SHA-256 hashes from `engine/uv.lock` in an isolated stage, installs build and runtime packages with `pip install --require-hashes --only-binary=:all:`, builds the `bookward-engine` wheel offline (`--no-build-isolation --no-index`), and installs `/wheels` offline with `--no-index --only-binary=:all:`.

When modifying `engine/pyproject.toml`, `uv` tooling, or updating Python dependencies:

1. Keep `[build-system].requires` and `[dependency-groups].build` identical and version-pinned.
2. Refresh `engine/uv.lock` with `uv lock --project engine`; CI syncs with `--locked` and fails if the manifest and lockfile drift.
3. Keep the `0.13.10` `uv` pin aligned across `.github/workflows/ci.yml` (`astral-sh/setup-uv` with `require-checksums: true`, supplying `checksum` when the pinned `uv` release is newer than `setup-uv`'s bundled table) and `engine/Dockerfile`, and compatible with `[tool.uv]` `required-version` (`~=0.13.0`).
4. Ensure every runtime and `build`-group package in `engine/uv.lock` provides compatible CPython 3.12 glibc `linux_aarch64` and `linux_x86_64` binary wheels with `sha256` hashes; `engine/tests/test_release_workflow.py` verifies this offline under `uv run --project engine pytest -q -n auto --dist worksteal engine/tests` both locally and in `.github/workflows/ci.yml`.

## Hygiene and security

- Never commit `.env` files, SQLite database files (`*.db*`, `*.sqlite*`), API keys, webhook URLs, credentials, or `secret.key` files.
