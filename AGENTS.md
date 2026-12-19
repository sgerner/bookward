# Bookward

- Web (`src/`) uses Node 24, SvelteKit, Svelte 5 and TypeScript. Run focused Vitest projects (server, runes or serialized Chromium variants). Set `CHROME_BIN` if needed.
- Engine (`engine/afterword_engine/`) uses Python 3.12, FastAPI and SQLite. Run `uv run --project engine pytest`. Tests isolate storage, disable background loops, reduce KDF cost, skip rate-limit waits and block external sockets. Read [fixtures and overrides](docs/agent-verification.md#offline-engine-test-harness-and-background-loops) before changing these behaviors or testing catalogs.
- Before a PR, run the [CI checks](.github/workflows/ci.yml) in [agent verification](docs/agent-verification.md), including smoke and reflow checks. Full-stack and container checks require Docker.
- Finish with strict `npm run check` even if using `npm run check:watch`. Fix type errors and Svelte, accessibility and CSS warnings at source. Limit necessary `svelte-ignore` exceptions to individual elements.
- Label inputs, preserve visible keyboard focus and reachability, and respect `prefers-reduced-motion`.

## Engine dependencies and lockfiles

- Pin identical build requirements in `[build-system].requires` and `[dependency-groups].build`. Refresh the sole lockfile with `uv lock --project engine` and sync with `--locked`.
- Align the exact uv pin in `.github/workflows/ci.yml` and `engine/Dockerfile` with `engine/pyproject.toml`'s `required-version` range. Require setup-uv checksums and supply an explicit checksum for versions outside its table.
- Require hashed CPython 3.12 glibc wheels for both linux_aarch64 and linux_x86_64 across runtime and build packages. Preserve offline wheel builds and binary-only hashed installs. Verify with `uv run --project engine pytest engine/tests/test_release_workflow.py`.

## Hygiene and security

- Never commit `.env` files, SQLite database files (`*.db*`, `*.sqlite*`), API keys, webhook URLs, credentials, or `secret.key` files.
