# Developing Bookward

[Bookward](../README.md) · [All guides](README.md)

## Quick start for development

### Prerequisites

- Node.js 24 (24.x)
- Python 3.12 or newer
- [uv](https://docs.astral.sh/uv/) for the Python environment
- Headless Chrome or Chromium for `npm test` browser specs (resolved from `CHROME_BIN`, standard OS paths, `PATH`, or `~/.cache/ms-playwright`)
- Docker and Docker Compose are optional for local development

### 1. Install dependencies

~~~
git clone https://github.com/sgerner/bookward.git
cd bookward

npm ci
uv sync --project engine --extra dev --locked
~~~

`.npmrc` blocks npm install scripts during `npm ci`, so `.svelte-kit` types are synced when you run `npm run dev`, `npm run check`, or `npm run build`.

If you do not use `uv`, create a virtual environment and install the engine package directly:

~~~
python3.12 -m venv engine/.venv
. engine/.venv/bin/activate
pip install -e engine
~~~

### 2. Start the recommendation engine

From the repository root, in one terminal:

~~~
AFTERWORD_DB=./data/afterword.db \
  uv run --project engine uvicorn afterword_engine.main:app \
  --reload --host 127.0.0.1 --port 8000
~~~

The `AFTERWORD_` environment prefix and `afterword_engine` Python package are retained for compatibility with the project's earlier name.

### 3. Start the web app

In a second terminal:

~~~
ENGINE_URL=http://127.0.0.1:8000 \
  npm run dev -- --host 127.0.0.1 --port 5173
~~~

Open <http://127.0.0.1:5173>. The engine creates the SQLite database and a clearly labeled, sanitized demo catalog on a fresh install. Those books are sample data, not a live editorial feed; disable the demo source from **Sources** when you are ready to use your own inputs.

On a new install, open `/login` and choose a username, optional display name, and password for the first administrator. The first account created claims administration, and setup closes automatically afterward. Existing installs with `AFTERWORD_AUTH_USERNAME` and `AFTERWORD_AUTH_PASSWORD` (plus optional `AFTERWORD_AUTH_DISPLAY_NAME`) migrate those credentials to the first administrator account automatically. After that migration, account passwords live as Argon2id hashes in Bookward's identity registry; the environment password is no longer used.

For import and source setup, follow [Your first picks](../README.md#your-first-picks).

## How the app fits together

~~~
CSV / TSV exports + Goodreads shelf + trusted public lists
                    |
                    v
          FastAPI engine + SQLite
          import -> enrich -> score
                    |
                    v
              SvelteKit UI
       explain -> shortlist -> decide
                    |
          +---------+----------+
          |                    |
       Librarr            Discord / SMTP
     (optional)           weekly digest
~~~

Bookward is deliberately split into a friendly web UI and an independent engine. The engine keeps working when the browser is closed: it owns source refreshes, scoring jobs, cover enrichment, digest scheduling, and the SQLite shortlist and read history. See [the reading workflow guide](reading-workflow.md) for the shortlist and read-history behavior.

The [discovery slate policy](discovery-slate-diversity.md) explains how Bookward limits repeats across pages and records changes to the order.

## Testing and quality checks

Run the same checks used by CI before opening a pull request:

~~~
# Frontend (npm test requires headless Chrome or Chromium; set CHROME_BIN to override)
npm run check
npm run build
BOOKWARD_REQUIRE_CLIENT_MANIFEST=1 npm test

# Engine
uv sync --project engine --extra dev --locked
uv run --project engine python -c 'import pathlib, tomllib; d = tomllib.loads(pathlib.Path("engine/pyproject.toml").read_text(encoding="utf-8")); req, grp = d["build-system"]["requires"], d["dependency-groups"]["build"]; assert req == grp, f"build-system.requires ({req}) != dependency-groups.build ({grp})"'
uv run --project engine pytest -q -n auto --dist worksteal engine/tests
uv run --project engine python -m compileall -q engine/afterword_engine

# First-run web/engine integration, with isolated temporary data (requires the web build)
uv run --project engine python scripts/community_smoke.py

# Optional container validation and disposable full-stack container smoke check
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

The frontend suite covers Svelte/type checks, Node unit tests, and real headless Chrome/Chromium DOM tests (set `CHROME_BIN` to use a specific browser binary when Chrome or Chromium is not at a standard OS path, on `PATH`, or in `~/.cache/ms-playwright`); `npm run check` fails on Svelte warnings (compiler, accessibility, and CSS).

The engine suite covers imports, source validation, scoring, jobs, Librarr idempotency, digest delivery, and secret handling, and runs across CPU cores with `pytest-xdist` (`-n auto --dist worksteal`). Engine `pytest` runs offline with fast KDF fixtures by default: `engine/tests/conftest.py` disables startup background loops (`settings.enable_background_loops = False` via an autouse fixture), substitutes lightweight `Argon2id` and `PBKDF2` work factors (use `@pytest.mark.production_kdf` or the `restore_production_kdf` fixture to verify production KDF parameters and flush `_VERIFIED_TOKEN_DIGESTS`), skips Open Library rate-limit sleeps, and blocks non-loopback network sockets so unmocked external calls fail immediately while allowing loopback (`127.0.0.1`, `::1`, `localhost`), ASGI `TestClient`, and `respx` or `httpx.MockTransport` mocks. Production runs, Docker containers, and `scripts/community_smoke.py` keep `AFTERWORD_ENABLE_BACKGROUND_LOOPS=true` and full production KDF work factors by default; see [AGENTS.md](../AGENTS.md) for per-test overrides. The GitHub Actions workflow also runs CodeQL, dependency review, and both Docker image builds with container startup and HTTP smoke checks on pull requests.

## Contributing

### Improving recommendation ranking

Compare your branch with main on the same 384 readers and the same candidate pools. From the repository root, run the following with Python 3.12 and uv.

```bash
git fetch origin main
uv sync --project engine --extra dev --locked
uv run --project engine --locked python engine/scripts/benchmark_ranking.py --base origin/main --markdown
```

For [ranking-related PRs](contributing-ranking.md#automatic-pr-comparison), GitHub Actions posts the results and updates the same comment when you push. If your change falls outside the automatic checks, include the table yourself. Report how many more highly rated books reach the first eight, how many low-rated books appear alongside them and whether unfamiliar authors benefit. The [ranking contribution guide](contributing-ranking.md) covers controls, uncertainty, independent confirmation and a copyable PR checklist. A gain on this reused sample alone cannot establish a better production default.

### General workflow

Bookward is easier to improve when changes are small, understandable, and easy to try. A good contribution can be a bug fix, a clearer explanation, an accessible UI improvement, a new source adapter, or a better developer workflow.

1. Open an issue for a larger behavior change, or start with a focused branch from `main`:

   ~~~
   git switch -c feat/describe-your-change
   ~~~

2. Make the smallest change that solves the problem. Keep product copy friendly and direct.
3. Run the relevant checks from [Testing and quality checks](#testing-and-quality-checks).
4. For UI changes, include before/after screenshots in the pull request and check the layout at narrow and wide widths.
5. Keep controls keyboard reachable, provide labels for new inputs, preserve visible focus, and respect `prefers-reduced-motion`.
6. Open a pull request against `main` with a short summary, testing notes, and any setup or migration detail a reviewer needs.

Please do not commit `.env` files, database files, API keys, webhook URLs, SMTP credentials, or generated secret keys. Use the sanitized demo catalog or redacted fixtures when adding examples. See [SECURITY.md](../SECURITY.md) for vulnerability reports.

## Project map

~~~
src/                         SvelteKit UI, form actions, and browser theme handling
engine/                      FastAPI ingestion, jobs, scoring, SQLite, and integrations
engine/tests/                Python engine tests
src/**/*.spec.ts             Frontend and server unit tests
static/                      Favicon, manifest, and static web assets
docs/screenshots/            README screenshots from the sanitized demo
compose.yaml                 Local Docker stack
compose.gpu.yaml             Optional NVIDIA/Ollama override
.github/workflows/            CI, CodeQL, dependency review, and image publishing
~~~

## Automation and releases

Every push to `main` and every pull request runs frontend checks, engine tests, Python compilation, CodeQL analysis, dependency review, and both Docker builds with npm install scripts blocked via `.npmrc` and `--ignore-scripts`. Dependabot checks npm, Python, Docker, Docker Compose, and GitHub Actions dependencies weekly, and `npm test` fails if unreviewed Linux install scripts enter `package-lock.json`.

Pushing a tag matching `vMAJOR.MINOR.PATCH` runs the complete CI checks before publishing the Bookward and engine images to GitHub Container Registry as the version tag. Only the highest numeric release tag also publishes `latest`. Manual publishing must also select a version tag; branches cannot overwrite release images.
