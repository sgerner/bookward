# Bookward

[![CI](https://github.com/sgerner/bookward/actions/workflows/ci.yml/badge.svg)](https://github.com/sgerner/bookward/actions/workflows/ci.yml)

### A private, explainable way to find your next great read.

Bookward turns your reading history and the book lists you trust into a calm, personal shortlist. It runs on your own machine, shows why a recommendation appeared, and lets you send only the books you approve to Librarr.

It is for readers who want recommendations that feel personal without handing their entire library to another black-box service.

## See it in action

These screenshots use Bookward's bundled, sanitized demo catalog and default connection settings. A fresh install includes a small sample so you can explore before connecting your own library. The captures use dark mode with the default Cerberus theme. Desktop images are 1600 × 1000; mobile images use a 390 × 844 CSS pixel viewport and are saved at 2× resolution.

### Desktop

![Bookward's Discover screen in dark Cerberus mode, featuring the top pick, ranked book cards with covers and metadata, a Search and filters control, and one-row shortlist, pass, and one-click snooze actions.](docs/screenshots/discover.png)

![Bookward's Sources screen in dark Cerberus mode, showing the bundled demo list, public feeds, refresh cadence, source controls, and add-source form.](docs/screenshots/sources.png)

![Bookward's tabbed Settings screen in dark Cerberus mode, showing the section tabs and the Library tab's export options.](docs/screenshots/settings.png)

### Mobile

<table>
  <thead>
    <tr><th scope="col">Discover</th><th scope="col">Sources</th><th scope="col">Settings</th></tr>
  </thead>
  <tbody>
    <tr>
      <td><a href="docs/screenshots/discover-mobile.png"><img src="docs/screenshots/discover-mobile.png" alt="Bookward's Discover page on a mobile viewport, showing the featured top pick, ranked book cards, and bottom navigation." width="220"></a></td>
      <td><a href="docs/screenshots/sources-mobile.png"><img src="docs/screenshots/sources-mobile.png" alt="Bookward's Sources page on a mobile viewport, showing the source list and filters." width="220"></a></td>
      <td><a href="docs/screenshots/settings-mobile.png"><img src="docs/screenshots/settings-mobile.png" alt="Bookward's Settings page on a mobile viewport, showing the section tabs and library export options." width="220"></a></td>
    </tr>
  </tbody>
</table>

Choose the feeds that shape your recommendations. A permanent source can refresh on a schedule; a one-time import stays in your discovery pool without being polled again. Settings is where you import reading history, choose an embedding provider, connect Librarr, and optionally configure a weekly digest.

## Why Bookward?

- **Your data stays with you.** Bookward is self-hosted, uses SQLite, and does not ask for Goodreads or StoryGraph credentials. The default Docker binding is localhost.
- **Recommendations are explainable.** Each book includes a match score, source, and plain-language reasons instead of an unexplained ranking.
- **You control the inputs.** Import your history from Goodreads, The StoryGraph, BookWyrm, Calibre, Open Library, OpenReads, or LibraryThing, keep or disable the bundled upcoming-book sample, and add public lists from publishers, booksellers, newsletters, or other trusted sources.
- **Discovery stays focused.** Shortlist recommendations, mark books Read to add them to your history, or find them in Librarr. Bookward does not track reading progress.
- **Automation is optional and gentle.** Scheduled source refreshes and weekly Discord or email digests are off until you choose them. Delivery is recorded and retryable.
- **It is comfortable to use.** The responsive interface includes keyboard-friendly controls, a skip-to-content link, accessible labels, light/dark/system modes, and reduced-motion support.

## Features

### For readers

- Import a complete CSV or TSV export (up to 10 MB or 20,000 books) from Goodreads, The StoryGraph, BookWyrm, Calibre, Open Library, OpenReads, LibraryThing, Hardcover, or Fable — including fractional ratings, read dates, and unread shelves — or extract metadata locally in your browser from EPUB/OPF files and Calibre `metadata.db` libraries.
- Refresh your 100 most recent Goodreads reads from a public read shelf. Goodreads retired its RSS feeds in October 2026, so Bookward uses the public shelf widget, which has ratings but no read dates; import a CSV export to add dates.
- Scan physical book ISBN barcodes directly with your device camera in **Check a book** to look up a title against your library and taste profile.
- Combine reading history with author, subject, text-similarity, and soft-ranked **Mood & Pace** filters (persisted in Discover and Shortlist URLs).
- Review recommendations in Discover's refreshed layout — featuring a highlighted top pick, glassmorphic filter panels, and one-row actions — to shortlist, pass, or **one-click Snooze** for a configurable duration (with expiring deferral dates, shortlist snooze, and started-series holds). Undo a recent choice, or revisit passed and deferred books from Past decisions.
- Search Librarr directly from a recommendation as the lead Discover action, add a matching ebook or audiobook, auto-shortlist added titles, and automatically resurface Librarr downloads that fail or never arrive.
- Explore your **Reading History** rebuilt around your books: save favorite **quotes** with spaced-repetition review and mastery controls, track copy-level call numbers, disposition, replacement values, and annual book spending, and view your reading year wrap-up.
- Choose from 24 WCAG-calibrated visual themes and light, dark, or system appearance modes, organized in a clean tabbed Settings view.

### For curious tinkerers

- Start with a zero-download local hashing embedder that works on CPU-only machines.
- Switch to FastEmbed, Ollama, or an OpenAI-compatible remote embedding endpoint when you want to experiment.
- Add permanent feeds or one-time imports from public, HTTPS-accessible pages, or batch-import and export custom feed subscriptions as OPML.
- Set source refresh cadence to manual-only, every 6 hours, daily, or weekly.
- Send weekly digests to Discord, SMTP email, or both, with minimum-score and “only new books” controls. Emails include an HTML version with covers and synopses (covers load from their original image hosts) and a plain-text version.
- Automatic retries keep the original order and skip books that are now read, muted, or otherwise ineligible. They leave gaps unfilled. A manual retry sends the stored message only if all its picks are still eligible. When delivery completes, “only new books” remembers picks from every successful channel.
- Digests can also list loans, hold pickups, and snoozed books due soon (14 days by default, plus anything overdue), and are then sent for those deadlines even with no new books. This is off by default: turning on “Include upcoming deadlines” in Settings sends the names of people and libraries books are loaned to or from to every enabled channel. The same dates download from Settings as a reading calendar (`.ics`).

### For self-hosters

- SvelteKit frontend and FastAPI engine run independently, with no external scheduler required.
- SQLite stores a separate catalog, reading history, shortlist, settings, and jobs for each account in one persistent volume.
- Scheduled, WAL-safe database snapshots, manual backups, and an in-app restore flow help recover a self-hosted installation.
- Integration keys are encrypted in the engine database and are never returned to the browser.
- Public source fetching rejects private, loopback, link-local, and metadata addresses.
- Docker images are built in CI and published to GitHub Container Registry from version tags.

## API

Bookward exposes a versioned API for automations and other applications. Open Settings → API access, name a token, choose read-only or read-and-write access and an expiration window, and select **Generate token**. The full token is displayed only once; store it in the calling application and revoke it from the same screen if it is no longer needed.

When upgrading an existing install, restart the engine once so pending SQLite migrations are applied. Read history is preserved. The migration removes the old Up next, Reading, and Finished progress records.

The public base URL is:

~~~
https://your-bookward-host.example/api/v1
~~~

Send the token with every request:

~~~bash
curl https://your-bookward-host.example/api/v1/recommendations \
  -H 'Authorization: Bearer bkw_…'
~~~

The v1 API supports recommendations and feedback, source listing and management, Goodreads RSS imports, sync and scoring jobs, job status, and the Librarr search/download integration. The most commonly used routes are:

- `GET /api/v1/overview` — recommendations, reading history, sources, and safe settings.
- `GET /api/v1/recommendations` — filter with `status=recommended|saved|imported|decisions|rejected|maybe_later|all`, cap with `limit`, and page with `offset`.
- `POST /api/v1/recommendations/{id}/feedback` — send `{"action":"save"}`, `reject`, or `restore`, or snooze a book with `{"action":"maybe_later","defer_until":"YYYY-MM-DD"}`. Only `reject` is a negative learning signal; snoozing is neutral.
- `POST /api/v1/recommendations/{id}/undo` — send `{"decision_id":123}` from a recent feedback response to undo the latest choice.
- `GET /api/v1/sources` — list configured sources.
- `GET /api/v1/sources/opml` and `POST /api/v1/sources/opml` — export enabled custom feeds as OPML 2.0 XML or batch-import an OPML subscription file (up to 2 MB or 250 feeds).
- `POST /api/v1/sync` — queue a source refresh and return a job ID.
- `GET /api/v1/jobs/{id}` — check a background job.

Interactive v1 API documentation (self-hosted Swagger UI with no external CDN requests) is served on the public Bookward web origin at `/api/v1/docs`, and the filtered v1 OpenAPI JSON schema is available at `/api/v1/openapi.json`. The web application proxy keeps `/api/v1` and its documentation available at the public Bookward URL without exposing the engine.

Keep the engine port private; the versioned web proxy is the intended external API boundary. New personal API tokens default to read-only access (`GET` endpoints only) with a 90-day expiration, and can also be created with read-and-write access and 7-day, 30-day, 1-year, custom (1–366 days), or no-expiration lifetimes; existing legacy tokens retain read-and-write access without expiration until revoked. Revoke unused or compromised tokens promptly in Settings.

### Atom feeds

Bookward also exposes read-only, revocable Atom 1.0 feeds for **Discover** (`/feeds/{token}/discover.atom`), **Shortlist** (`/feeds/{token}/shortlist.atom`), and non-semantic **saved views** (`/feeds/{token}/views/{preset_id}.atom`). Generate and revoke `bkf_` feed tokens under **Settings → Atom feeds**.

Because feed URLs carry a bearer credential in the request path, response headers (`Cache-Control: private, no-store` and `Referrer-Policy: no-referrer`) do **not** prevent HTTP servers or upstream reverse proxies from recording the path in request access logs. Bookward's FastAPI engine installs a `uvicorn.access` log filter that redacts `/feeds/{token}/…` and `/auth/setup-link/{token}` to `[redacted]`, and you should apply equivalent redaction (or disable access logging for those paths) in any reverse proxy placed in front of Bookward:

- **Nginx** — rewrite the path with `map` before logging in a custom `log_format`, or set `access_log off;` on `location ^~ /feeds/` and `location ^~ /auth/setup-link/`:

  ~~~nginx
  map $request_uri $bookward_redacted_uri {
      ~^/(feeds|auth/setup-link)/[^/?#]+(.*)$ /$1/[redacted]$2;
      default $request_uri;
  }

  log_format bookward_redacted '$remote_addr - $remote_user [$time_local] '
                               '"$request_method $bookward_redacted_uri $server_protocol" '
                               '$status $body_bytes_sent "$http_referer" "$http_user_agent"';
  access_log /var/log/nginx/bookward.access.log bookward_redacted;
  ~~~

- **Caddy** — redact `request>uri` in the structured access log filter (or use `log_skip` on a matcher for `/feeds/*` and `/auth/setup-link/*`):

  ~~~caddyfile
  log {
      format filter {
          fields {
              request>uri regexp "(/(?:feeds|auth/setup-link)/)[^/?#]+" "${1}[redacted]"
          }
      }
  }
  ~~~

- **Other proxies (Traefik, HAProxy, cloud load balancers)** — configure a path-redaction rule replacing the token segment after `/feeds/` and `/auth/setup-link/` with `[redacted]`, or disable access logging for those routes if your proxy cannot redact URI segments.

## How recommendations work

Discover ranks books from your enabled sources and one-time imports. To look beyond those sources, open **Sources → Import → From ratings** and choose **Preview suggestions**. With at least one rating of 3½ stars or higher, Bookward can suggest up to 20 books from a backlist stored on your server. Select the ones you want to add. Only imported picks enter the normal catalog checks. The preview can check content warnings against titles and tags only.

1. **Build the pool.** Feeds and one-time imports supply candidates. Reading exports and Goodreads imports tell Bookward which books you already know, which you liked and which you disliked. Excluding a read from recommendations also keeps its rating out of your taste profile.
2. **Check the details.** Bookward checks catalog identifiers, combines verified descriptions, subjects, publication dates and covers, and favors a synopsis over an opening sentence. It filters out recognized reads and books already on your shelves.
3. **Compare the text.** The default local base score compares exact words and two-word phrases, avoiding accidental matches between unrelated words that share a hash slot. It also checks title words separately when a long synopsis might hide a match. Optional embedding models can match related wording. Cached vectors remain available for search, feedback and variety checks. The engine validates their dimensions, content hashes and numeric values before reuse.
4. **Learn from ratings.** The engine considers your typical rating, the books closest to each candidate, author and series history, recurring subjects, reading dates and source weight. It gives more weight to patterns supported by several books. For books outside the reference, both the default model and optional embeddings can use likes and dislikes for authors, topics and distinctive title words. Verified subjects from rated reads stay separate from the text sent to embedding providers. Sparse records get less weight.
5. **Use community evidence.** The [bundled reference](engine/afterword_engine/reference/NOTICE.md) learns separately from books people chose, books they rated highly and books they disliked. Goodbooks supplies the ratings. Open Library and Seattle Public Library add subjects and other clues for books outside that collection. A weak topic guess is labeled as a possibility. The [reader model](docs/reader-model-study.md) runs on your server from 19.4 MiB of bundled data, with no additional GPU requirement. A verified catalog average can supply a smaller adjustment for an unmatched book.
6. **Use your feedback.** Saves, passes, Librarr imports and ratings of recommended books can adjust later recommendations. A neutral action replaces an earlier choice for the same book. Simply opening a book supplies no preference label.
7. **Reduce repetition.** Before pagination, the [variety pass](docs/discovery-slate-diversity.md) checks the previous eight picks for repeated contributors, series, sources and very similar descriptions. A book can move at most six places at a cost of up to five score points. Scores stay unchanged. The explanation records a promotion for variety.

The displayed **0–100 score** orders the current pool. A score of 80 does not mean an 80% chance of enjoying the book. The [ranking guide](docs/reader-ranking.md) explains how the signals combine. The [evaluation on held-out readers](docs/reader-model-results.md) reports highly rated picks, poorly rated picks and results for unfamiliar authors.

Verified work-level first publication year can contribute a [confidence-gated era preference](docs/publication-era-confidence-signal.md) learned separately for each profile. The bounded adjustment is at most two points and activates only when every chronological held-out fold shows a rating-prediction gain with positive day- and author-cluster confidence bounds, and the candidate has at least eight effective local reads, authors, and days with a 95% correction interval that excludes zero. Missing, conflicting, edition-only, future, or unsupported years stay neutral. The latest captured production-history replay abstained and changed 0 of 370 candidate scores.

Scoring jobs now archive the exact read/candidate inputs, vectors, and outputs behind materialized base scores. Recommendation runs keep a separate bounded snapshot of serving inputs and actual cached vectors, plus copies of cards that were served and later attributed actions. These records survive routine catalog refreshes and can contain book text and reading interactions. See [decision evidence and its retention controls](docs/recommendation-decision-evidence.md) for replay limits, incomplete-capture behavior, and privacy deletion requirements.

**Changing the ranking engine?** Start with the [contributor benchmark](docs/contributing-ranking.md). A [public Goodbooks sample](benchmarks/ranking/README.md) ships with the repository so you can compare your branch with main without a private library or a GPU.

To evaluate ranking changes against a private history of rated reads, run `engine/scripts/evaluate_historical_ratings.py` on a consistent read-only snapshot. Its `raw_ranking` report measures whether high scores identify 4–5-star books and low scores identify 1–2-star books, with top/bottom groups and score-decile summaries. Keep these ordering diagnostics separate from the calibrated star-error report: calibration can change score ordering. See [the historical replay protocol](docs/recommendation-historical-replay.md) for the command and limitations.

All experiment findings, corrected measurements and adoption decisions are in the [central experiment record](docs/recommendation-experiments.md). It includes the complete pipeline audit, enrichment and embedding comparisons, first-eight and combination studies, fresh reader judgments, and independent-reader checks. Richer read embeddings and the proposed 75/25 score blend were not adopted; the current kernel remains at power 8. Positive retrospective point estimates are not proof of live or cross-user recommendation gains.

Marking a recommendation or shortlisted book Read preserves its valid catalog ISBN even without a rating. Matching editions stay excluded when another source uses a different title or author spelling. Fresh, provider-consistent verified metadata work IDs also exclude matching editions, with identity proof retained in scoring evidence. The [already-read audit and completed repair](docs/recommendation-experiments.md#already-read-exclusion-audit-2026-10-03) distinguish missing history from exclusion defects.

Optional association providers start from a limited number of books rated four stars or higher. If you have logged a work more than once, the latest non-excluded entry decides whether it qualifies. A later low or missing rating keeps an older five-star copy out of the search. LibraryThing checks for an ISBN before applying the book and author limits. Run history counts the books selected for the provider, even if a lookup later fails.

Results still exclude your entire reading history, including disliked, unrated and excluded books. Shared checks use title and author, provider-scoped work IDs and valid ISBNs. Different known authors can share a title. An unknown author on either side retains a conservative title fallback. See [the association identity findings](docs/recommendation-experiments.md#association-source-identity).

### Catalog enrichment

Metadata backfills run in bounded background batches, including on existing installations. Candidate changes queue rescoring; empty or unverified read lookups are cached for 30 days; temporary provider failures become eligible for retry after 24 hours. These cooldowns also apply to failed lookups for a known work ID; an identity change makes the read eligible immediately. Each stored field records its provider and a bounded source projection. Full-title matching ignores known format and numbered-series annotations while preserving substantive subtitles, and publication dates retain their year, month, or day precision. Open Library requests share a one-request-per-second budget, and an unsuccessful lookup preserves an existing real cover.

Open Library and Google Books can supply different parts of a record. A Google Books API key is optional and free: it adds Google descriptions, covers, dates, and page counts to what Open Library and Apple Books provide. Without a key, Bookward never calls Google Books, because keyless requests share one exhausted daily quota. Each profile can save its own key in **Settings**, and an administrator can save an install-wide key there for every profile without one. The install-wide key is sealed with the account-registry key and is never shown again. To share a key a profile already saved, without displaying it, run `docker compose exec engine python -m afterword_engine.auth_admin promote-google-books-key <profile-id> --confirm` (`legacy` is the first profile on upgraded installs); the profile copy is removed once the install copy reads back. When Google reports that a key has reached its quota, Bookward pauses requests for it (daily limits reset at midnight Pacific time) and looks up books that still lack details after the reset. A provider outage or rate limit is recorded separately from a catalog identity mismatch. Verified read metadata is cached separately for inspection and future evaluations; it is not added to the historical scoring embeddings. Enrichment preserves imported titles, authors, ISBNs, ratings, and read dates; changing a read's identity invalidates its cached metadata.

Page counts can vary by edition. When Google Books returns a matching ISBN and the volumes agree on length, Bookward prefers that count to an Open Library work median. Other counts can be estimates. When a feed first identifies an edition, Bookward drops an earlier unverified estimate so the catalog can fill in the correct length. Marking a recommendation as read carries over its page count when the edition matches and preserves a count already in your reading history.

### Limitations

- **The source list sets the boundaries.** A book outside your enabled feeds and imports is not available to rank. Incomplete or quiet sources can make the pool small or repetitive.
- **Book details can be sparse or wrong.** Public catalogs do not always have reliable summaries, subjects, dates, or edition matches. Sparse details reduce the influence of text similarity, but the engine cannot fill in information that is missing.
- **Reading history only tells part of the story.** Ratings and titles do not explain why you liked a book, what mood you were in, or what you want to read next. The default local text matcher is simple; richer embedding models still depend on accurate book text.
- **Personalization needs feedback.** A small number of ratings or shortlist/pass actions may not reveal a stable preference. An unseen or unrated book is not treated as a negative signal.
- **The score is a heuristic.** Scores are designed to rank the available books, not to promise enjoyment or make an objective quality judgment. Explanations can also be brief when there is little evidence.

The default hashing provider runs on the Bookward engine host. If you choose a remote embedding endpoint, the book text used to create embeddings is sent to that endpoint for processing.

## How the app fits together

~~~
CSV / TSV exports + Goodreads RSS + trusted public lists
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

Bookward is deliberately split into a friendly web UI and an independent engine. The engine keeps working when the browser is closed: it owns source refreshes, scoring jobs, cover enrichment, digest scheduling, and the SQLite shortlist and read history. See [the reading workflow guide](docs/reading-workflow.md) for the shortlist and read-history behavior.

The [discovery slate policy](docs/discovery-slate-diversity.md) explains how Bookward limits repeats across pages and records changes to the order.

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

### 4. Make it yours

1. Open **Settings** and import a full CSV or TSV export from Goodreads, The StoryGraph, BookWyrm, Calibre, Open Library, OpenReads, LibraryThing, Hardcover, or Fable — or any custom CSV/TSV spreadsheet with `Title` and `Author` columns (plus optional `Rating`, `Status`, `Date Read`, and `ISBN` headers, or start from the **Download CSV template** button in **Settings**). RSS is useful for incremental Goodreads refreshes, while a file export brings in your completed read history and syncs `to-read` and `currently-reading` shelf priors (kept outside Read History and Shortlist).
2. Open **Sources** and keep only the public lists you trust. Add your own permanent feeds or one-time imports when you find a good list.
3. Review the explanation on each recommendation, then shortlist the books you want to keep.
4. Optionally connect Librarr under **Settings** and choose ebook or audiobook as the default waitlist format.
5. If you want a nudge, configure a weekly Discord or email digest. Use the per-channel test buttons before enabling it.

## Run with Docker

Docker is the easiest way to run Bookward as a small self-hosted service.

~~~
cp .env.example .env
~~~

Set `ORIGIN` and `AFTERWORD_PUBLIC_URL` to the exact URL readers will open (`.env.example` defaults both to `http://127.0.0.1:3000` for local HTTP runs). Plain-HTTP deployments (local or LAN without TLS) **must** set an explicit `http://...` `ORIGIN`; when both `ORIGIN` and `PROTOCOL_HEADER` are blank or unset, Bookward defaults to `https` with the request `Host` header for TLS-terminating reverse proxies (so `http://` mutation `Origin` headers are rejected with `403`). Behind a reverse proxy that forwards scheme and host headers, you can leave `ORIGIN` blank and set `PROTOCOL_HEADER=x-forwarded-proto` and `HOST_HEADER=x-forwarded-host`, **only** if the proxy strips or overwrites client-supplied copies of those headers and the web container port is not directly reachable by clients (a client reaching the port directly could send `x-forwarded-proto: http` and strip `Secure` from login and OIDC cookies). `ORIGIN`, `PROTOCOL_HEADER`, and `HOST_HEADER` are resolved strictly at runtime on the web container (`Dockerfile` `ARG ORIGIN` and `vite.config.ts` `paths.origin` build-time baking were removed — a breaking change if you previously passed `--build-arg ORIGIN=...` without setting runtime `ORIGIN`), so restart with `docker compose up -d` after changing them (no image rebuild needed). Generate a private service secret with `openssl rand -hex 32` and set `ENGINE_SERVICE_SECRET`; this protects private engine routes from other containers on the Docker network and lets the engine trust forwarded client IPs (`x-bookward-client-ip`) from the web server. **Security note:** in the default `compose.yaml` configuration (both `ADDRESS_HEADER` and `ENGINE_SERVICE_SECRET` unset), **everyone shares ONE sign-in lockout bucket** (the web container's peer IP), so 10 failed password guesses for an account (such as `admin`) from anywhere lock that account for everyone for 15 minutes, repeatably. Set `ENGINE_SERVICE_SECRET` to isolate direct socket peers, and behind a reverse proxy set **both** `ENGINE_SERVICE_SECRET` and `ADDRESS_HEADER` (for example `x-forwarded-for`) plus `XFF_DEPTH` so sign-in rate limiting isolates each visitor IP; setting `ADDRESS_HEADER` without `ENGINE_SERVICE_SECRET` fails closed at startup. The default `BIND_ADDRESS=127.0.0.1` keeps the service local. If `AFTERWORD_AUTH_PASSWORD` is already configured on an existing install, its username and password become the first administrator account on upgrade. For a new install, the first person to complete setup at `/login` becomes the administrator.

~~~
docker compose up --build -d
~~~

Open <http://127.0.0.1:3000>. Bookward stores the identity registry, each profile's SQLite database, and the generated encryption key in the `afterword-data` volume. Stop the stack with:

~~~
docker compose down
~~~

Bookward creates an online backup for each active profile every 24 hours and keeps the latest 7 profile snapshots in the separate `afterword-backups` Docker volume. It also backs up the account registry under `auth-registry/`. Each profile snapshot has a matching generated-key recovery file beside it; both files are owner-only in private directories. Settings shows the current profile's last successful backup, lets that profile create a snapshot, and restores only that profile after you type `RESTORE`. Restore makes an extra safety snapshot first. Configure `BACKUP_INTERVAL_HOURS=0` to disable scheduled snapshots; `BACKUP_RETENTION_COUNT` changes how many scheduled or manual snapshots are kept. Set `BACKUP_DIR` only to a directory mounted persistently into the engine container. For disaster recovery, preserve the `afterword-backups` volume separately from `afterword-data`; `docker compose down -v` removes both.

Profile snapshots include that profile's data and encrypted integration credentials. If Bookward starts on a missing data volume while snapshots already exist in `afterword-backups`, or rolls back an interrupted restore, it places a persistent recovery hold on that profile database or account registry, pausing scheduled snapshots and retention pruning—even across restores and confirmed manual backups—until a host operator inspects holds with `docker compose exec engine python -m afterword_engine.auth_admin holds` and explicitly releases the hold with `docker compose exec engine python -m afterword_engine.auth_admin release-hold <profile-id|auth> --confirm`. To clear a rate-limited sign-in lockout without restoring a snapshot, open **Manage accounts** and select **Unlock**, or run `docker compose exec engine python -m afterword_engine.auth_admin unlock <username>` (pass `--ip <ip-or-/24-or-/48-cidr>` to target a specific client address or logged subnet, `--sessions` to clear only `/account` session confirmation lockouts, or `--all` to clear every active lockout). If a sole administrator forgets their local password, a host operator can set a temporary password (revoking active browser sessions and personal API tokens, clearing sign-in lockouts, and requiring a password change on next sign-in) with `docker compose exec engine python -m afterword_engine.auth_admin reset-password <username> --confirm` (interactive masked prompt, or pass `--password-stdin` to read from stdin, for example `openssl rand -base64 18 | docker compose exec -T engine python -m afterword_engine.auth_admin reset-password <username> --confirm --password-stdin`, then share that password through a secure channel; plaintext password flags are not accepted and SSO-only accounts without a local username are rejected). If an interrupted profile restore cannot automatically roll back to its safety snapshot, **Manage accounts** surfaces the fenced profile ID and a host operator can inspect or unfence it via CLI with `docker compose exec engine python -m afterword_engine.auth_admin fenced` and `docker compose exec engine python -m afterword_engine.auth_admin clear-journal <profile-id> --confirm`. The shared identity registry also has a separate operator disaster-recovery command. Stop the engine before restoring it: `docker compose run --rm engine python -m afterword_engine.auth_admin list`, then `docker compose run --rm engine python -m afterword_engine.auth_admin restore <snapshot-id> --confirm`. Restore refuses to run while the engine holds its process lock, revokes all restored sessions and API tokens, preserves newer live profile databases, keys, backups, and interrupted-restore journals on disk, and scrubs accounts marked as deleted; users sign in again and integrations need new tokens. When Bookward generated the Fernet key, the private backup volume keeps a matching `secret.key` recovery file for each profile snapshot; restoring a snapshot restores that profile's generated key without touching the dedicated `auth_registry.secret.key` signing key (and if `AFTERWORD_SECRET_KEY` was configured later, Bookward still accepts a valid snapshot `.secret.key` sidecar and re-seals restored integration secrets under the active profile key). If you set `AFTERWORD_SECRET_KEY` yourself, generate a valid 32-byte urlsafe base64 Fernet key with `openssl rand -base64 32 | tr '+/' '-_'`: Bookward uses the raw key for the shared auth registry and `legacy` profile, derives isolated `HKDF-SHA256` Fernet keys per secondary profile, and atomically migrates (while keeping read/restore compatibility fallbacks for) pre-HKDF `AFTERWORD_SECRET_KEY` ciphertexts and pre-existing `.secret.key` files. That root key value is not copied into backups and must be restored from your deployment's secret store. Snapshot and key files never appear in browser responses. Keep both Docker volumes or copy the private backup directory to secure storage outside the host.

### Verify published container images

Tagged releases publish multi-platform container images (`linux/amd64`, `linux/arm64`) to GitHub Container Registry with signed Sigstore-backed SLSA build provenance attestations. With the [GitHub CLI](https://cli.github.com/), you can verify that either image tag or digest was built by the official Bookward release workflow before deploying it:

~~~bash
gh attestation verify oci://ghcr.io/sgerner/bookward:vX.Y.Z --repo sgerner/bookward
gh attestation verify oci://ghcr.io/sgerner/bookward-engine:vX.Y.Z --repo sgerner/bookward
~~~

You can also pass an immutable digest (`oci://ghcr.io/sgerner/bookward@sha256:<digest>` or `oci://ghcr.io/sgerner/bookward-engine@sha256:<digest>`) in place of the `:vX.Y.Z` tag.

### Accounts and single sign-on

The first administrator can create accounts at **Manage accounts**. Each account owns one profile, which Bookward opens automatically after sign-in; there is no profile-selection step. A password is a way to authenticate an account, not a profile identifier. New accounts receive a temporary password set by the administrator and must change it on first sign-in. Signed-in readers can update or clear their display name immediately under **Account** without ending sessions, rename their local username after password or recent-SSO step-up verification (rotating browser sessions while keeping reading history and personal `bkw_` API tokens intact), and link an OpenID Connect identity; enrolling a local username on an SSO-provisioned account automatically replaces the default `'SSO user'` placeholder label while preserving custom OIDC names, and later SSO sign-ins resolve that identity to the same account and profile. Matching email addresses never link accounts automatically. Readers can also reset their reading history, curation feedback, derived scores, and decision evidence with **Reset reading history** (`RESET`), disconnecting automatic Goodreads RSS polling and queueing fresh recommendations while keeping their Shortlist, login account, configured sources, and profile backup restore points, or permanently erase their account, sessions, API tokens, profile database, generated key, and profile snapshots (scrubbing older `auth-registry/` snapshots) with **Delete account** (`DELETE`) under **Account**, as long as the installation retains at least one active administrator. Administrators can switch accounts between `user` and `admin` roles (with step-up verification and typed demotion confirmation), reversibly disable/re-enable, or permanently delete other accounts (with password re-authentication and typed username confirmation) from **Manage accounts**, and host operators can promote or demote accounts via `docker compose exec engine python -m afterword_engine.auth_admin set-role <username> <user|admin> --confirm` while retaining at least one active administrator; scheduled backups prune expired snapshots for disabled profiles.

Each profile has its own data store. Candidate pools and discovery decisions, read history, shortlists, sources, recommendations and learning history, jobs, API tokens, and integration settings stay with that profile. Signing in to another account opens its separate data. Embeddings are also stored per profile today, so the same book may be embedded more than once.

Configure one OpenID Connect provider with `OIDC_ISSUER`, `OIDC_CLIENT_ID`, and `OIDC_CLIENT_SECRET`. `OIDC_REDIRECT_URI` is optional; when omitted, Bookward uses `{AFTERWORD_PUBLIC_URL}/auth/oidc/callback` (and requires `https://` whenever `OIDC_ISSUER` uses `https://`; plain `http://localhost`, `http://127.0.0.1`, or `http://[::1]` callbacks are allowed when `OIDC_ISSUER` uses loopback or allowlisted HTTP. With an HTTP issuer, non-loopback HTTP callbacks also require the callback hostname in `OIDC_ALLOWED_HOSTS`). To connect to a private or Docker HTTP provider (such as `http://keycloak:8080`), list its hostname in `OIDC_ALLOWED_HOSTS` (or `AFTERWORD_OIDC_ALLOWED_HOSTS` for local non-Compose runs). Set `OIDC_AUTO_PROVISION=true` only when every authenticated identity from the configured issuer should receive a profile automatically. Automatically provisioned identities receive regular reader accounts with new profiles; OIDC does not automatically create administrators. The default is `false`, so SSO identities must first be linked to an existing account. SSO uses authorization code flow with PKCE and validates issuer, audience, signature, state, nonce, and redirect configuration.

Set `OIDC_AUTO_LOGIN=true` to send unauthenticated visitors directly to the configured SSO provider instead of showing the Bookward login form first. After sign-out, Bookward shows the login form without immediately signing the same browser back in. Use `/login?manual=1` to open the local login form directly; `OIDC_AUTO_LOGIN` defaults to `false`.

Candidate pools, reads, shortlists, sources, learning history, jobs, API tokens, and integration settings are stored in separate SQLite files per profile. Bookward currently keeps embeddings inside each profile database; this spends more disk and compute while preserving the same isolation boundary.

The default `local` embedding backend needs no model download and works on CPU-only machines. Optional alternatives include FastEmbed, an Ollama model, or an OpenAI-compatible endpoint. OpenAI-compatible endpoints must return one vector per input with unique integer indexes from 0 to N−1; responses without indexes are rejected because their input order cannot be verified. Use the Ollama backend for Ollama's separate embedding protocol. To try Ollama locally:

~~~
docker compose --profile ollama up --build -d
docker compose exec ollama ollama pull qwen3-embedding:0.6b
~~~

For NVIDIA acceleration, install the NVIDIA Container Toolkit and add the GPU Compose override:

~~~
docker compose -f compose.yaml -f compose.gpu.yaml \
  --profile ollama up --build -d
~~~

If Librarr runs in another container, put both services on the same Docker network, allow its hostname through `LIBRARR_ALLOWED_HOSTS`, and use its internal URL (usually `http://librarr:5050`) in **Settings**.

## Configuration at a glance

Copy `.env.example` to `.env` for Docker, or export variables in the shell for a local run.

| Variable | Purpose |
| --- | --- |
| `ORIGIN` | Canonical browser origin checked at runtime for mutations and `Secure` cookies (moved from build-time `ARG ORIGIN` / `paths.origin` to runtime). Plain-HTTP deployments **must** set an explicit `http://...` URL; when both `ORIGIN` and `PROTOCOL_HEADER` are blank, Bookward defaults to `https` with the request `Host` header. |
| `PROTOCOL_HEADER` / `HOST_HEADER` | Optional reverse-proxy header names (such as `x-forwarded-proto` and `x-forwarded-host`) read at runtime when `ORIGIN` is blank. Must **only** be set behind a proxy that strips/overwrites client-supplied copies without direct port access (otherwise a client could send `x-forwarded-proto: http` and make login/OIDC cookies lose `Secure`). Untrusted `X-Forwarded-*` headers are stripped unless configured here. |
| `AFTERWORD_PUBLIC_URL` | Base URL included in Discord and email digest links, and the default `{AFTERWORD_PUBLIC_URL}/auth/oidc/callback` OIDC callback base when `OIDC_REDIRECT_URI` is blank (must use `https://` when `OIDC_ISSUER` uses `https://`). |
| `BIND_ADDRESS` | Host interface for the Docker web port; keep `127.0.0.1` unless you have a secured deployment. |
| `HOST_PORT` | Host TCP port mapped to container port `3000` in Docker Compose; defaults to `3000`. Update `ORIGIN` and `AFTERWORD_PUBLIC_URL` to match when changing it for direct HTTP access. |
| `ADDRESS_HEADER` / `XFF_DEPTH` | Optional reverse-proxy client IP header (such as `x-forwarded-for`) and trusted proxy hop count for the web container (`ENGINE_SERVICE_SECRET` is required when `ADDRESS_HEADER` is set). Leave `ADDRESS_HEADER` blank for direct socket detection. In the default configuration (no `ADDRESS_HEADER` and no `ENGINE_SERVICE_SECRET`), **everyone shares ONE lockout bucket** (ten bad passwords for an account lock that account for everyone for 15 minutes, repeatably). |
| `BODY_SIZE_LIMIT` | Maximum HTTP request body accepted by the Node web server; defaults to `12M` so CSV and TSV library exports up to 10 MB (20,000 books) can upload. |
| `AFTERWORD_AUTH_USERNAME` / `AFTERWORD_AUTH_DISPLAY_NAME` / `AFTERWORD_AUTH_PASSWORD` | Optional one-time bootstrap username, display name, and password for the first administrator, or compatibility migration from existing Basic authentication. |
| `ENGINE_SERVICE_SECRET` | Private credential shared by the web and engine containers; required for the engine to accept forwarded client IPs and required when `ADDRESS_HEADER` is configured. When unset, all requests through the web container share one lockout bucket. |
| `OIDC_ISSUER`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET` | Optional OpenID Connect provider configuration. |
| `OIDC_REDIRECT_URI` | Optional exact callback URL registered with the provider; defaults to `{AFTERWORD_PUBLIC_URL}/auth/oidc/callback` and must use `https://` when `OIDC_ISSUER` uses `https://`. |
| `OIDC_AUTO_PROVISION` | Allow any valid identity from the configured issuer to create a profile; defaults to `false`. |
| `OIDC_AUTO_LOGIN` | Redirect unauthenticated visitors directly to the configured OIDC provider; defaults to `false`. |
| `OIDC_ALLOWED_HOSTS` | Comma-separated private or local hostnames explicitly allowed for OpenID Connect discovery, token/JWKS/userinfo requests, and browser authorization redirects over plain HTTP (`AFTERWORD_OIDC_ALLOWED_HOSTS` for local engine runs; empty by default). |
| `AFTERWORD_DB` | SQLite path for a local engine run. Docker uses `/data/afterword.db`. |
| `EMBEDDING_BACKEND` / `EMBEDDING_MODEL` | Provider and model selected by the engine. |
| `EMBEDDING_URL` / `EMBEDDING_API_KEY` | Endpoint and optional key for remote or Ollama providers. |
| `SOURCE_SYNC_INTERVAL_HOURS` | First-install default for permanent-source polling; the UI can change it later. |
| `AFTERWORD_SECRET_KEY` | Optional 32-byte urlsafe base64 Fernet root key (`openssl rand -base64 32 | tr '+/' '-_'`). Validated at startup with whitespace trimmed; uses the raw key for the shared auth registry and `legacy`, derives per-profile `HKDF-SHA256` Fernet keys for secondary profiles, and migrates/falls back from pre-HKDF `AFTERWORD_SECRET_KEY` ciphertexts and pre-existing `.secret.key` files. If omitted, Docker manages dedicated key files in its data volume. |
| `BACKUP_INTERVAL_HOURS` | Scheduled SQLite snapshot cadence; set `0` to disable. Defaults to 24 hours. |
| `BACKUP_RETENTION_COUNT` | Number of newest automatic and manual snapshots to retain. Defaults to 7. |
| `BACKUP_DIR` | Optional backup path inside the engine container for Docker Compose (`compose.yaml` maps `BACKUP_DIR` to `AFTERWORD_BACKUP_DIR=${BACKUP_DIR:-/backups}` on the `afterword-backups` Docker volume); mount it persistently when set. Standalone `bookward-engine` containers (defaulting to `/backups`) and local engine runs (defaulting to `<AFTERWORD_DB parent>/backups`) read `AFTERWORD_BACKUP_DIR` directly — `Settings` (`env_prefix="AFTERWORD_"`, `extra="ignore"`) ignores unprefixed `BACKUP_DIR` outside Compose. |
| `RETENTION_ENABLED` | Default for scheduled background pruning of aged unattributed telemetry, dismissed/stale embeddings, and terminal operational rows (`AFTERWORD_RETENTION_ENABLED` for local engine runs); defaults conservatively to `false` and can be toggled per profile in Settings. |
| `EVIDENCE_ROTATION_ENABLED` | Default for rotating unreferenced scoring batches and oldest unattributed replay snapshots when the 2 GiB evidence budget crosses 80% (`AFTERWORD_EVIDENCE_ROTATION_ENABLED` for local engine runs); defaults conservatively to `false` and can be toggled per profile in Settings. |
| `COMMUNITY_RATINGS_ENABLED` | Defaults to `true`. Set `false` to disable all bundled public references, catalog rating adjustments and the **From ratings** preview. For the engine outside Compose use `AFTERWORD_COMMUNITY_RATINGS_ENABLED`. Restart the engine to queue a background refresh of stored rankings. |
| `LLM_TASTE_ENABLED` | Defaults to `false`. With Claude scoring configured, use a [compact taste profile and relevant examples](docs/llm-taste.md) for each profile. Enabling it can **charge for rescoring the entire candidate pool**. |
| `LLM_PAIRWISE_ENABLED` | Defaults to `false`. Replaces listwise reranking across the installation with [local Ollama comparisons of adjacent books](docs/pairwise-reranking.md). Profiles without an eligible local reranker keep their base order at this step. |
| `EMBEDDING_ALLOWED_HOSTS` | Comma-separated private hostnames allowed to receive embedding requests; defaults to `ollama`. |
| `LIBRARR_ALLOWED_HOSTS` | Comma-separated private hostnames allowed to receive the Librarr API key. |
| `LLM_RERANK_ALLOWED_HOSTS` | Optional comma-separated local runtime hostnames explicitly opted in for LLM reranking (`AFTERWORD_LLM_RERANK_ALLOWED_HOSTS` for local engine runs; empty by default). If an API key is configured for an allowlisted `http://` host, the key is sent unencrypted over HTTP. |
| `ANTHROPIC_API_KEY` / `LLM_SCORING_MODEL` | Optional Claude predictions of ratings and saves, used as the main ranking signal; off until both are set. Every profile's rated titles, authors and ratings, and its suggestions' titles, authors, genres and descriptions with past saves and rejections, are sent to Anthropic. The key must belong to a single workspace. `claude-sonnet-5-6` is the tested model; `claude-opus-5-6` is also accepted. Each book is scored once and refreshed after 50 new ratings or 25 decisions; fewer than 25 waiting books are sent at most weekly. |
| `LLM_SCORING_MONTHLY_BUDGET_USD` | Hard monthly spending limit for those predictions, shared by all profiles; defaults to `10`. Ranking keeps using saved predictions when the limit is reached. |

The engine also persists source cadence and application settings in SQLite, so changes made in the UI survive restarts.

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

The engine suite covers imports, source validation, scoring, jobs, Librarr idempotency, digest delivery, and secret handling, and runs across CPU cores with `pytest-xdist` (`-n auto --dist worksteal`). Engine `pytest` runs offline with fast KDF fixtures by default: `engine/tests/conftest.py` disables startup background loops (`settings.enable_background_loops = False` via an autouse fixture), substitutes lightweight `Argon2id` and `PBKDF2` work factors (use `@pytest.mark.production_kdf` or the `restore_production_kdf` fixture to verify production KDF parameters and flush `_VERIFIED_TOKEN_DIGESTS`), skips Open Library rate-limit sleeps, and blocks non-loopback network sockets so unmocked external calls fail immediately while allowing loopback (`127.0.0.1`, `::1`, `localhost`), ASGI `TestClient`, and `respx` or `httpx.MockTransport` mocks. Production runs, Docker containers, and `scripts/community_smoke.py` keep `AFTERWORD_ENABLE_BACKGROUND_LOOPS=true` and full production KDF work factors by default; see [AGENTS.md](AGENTS.md) for per-test overrides. The GitHub Actions workflow also runs CodeQL, dependency review, and both Docker image builds with container startup and HTTP smoke checks on pull requests.

## Contributing

### Improving recommendation ranking

Compare your branch with main on the same 384 readers and the same candidate pools. From the repository root, run the following with Python 3.12 and uv.

```bash
git fetch origin main
uv sync --project engine --extra dev --locked
uv run --project engine --locked python engine/scripts/benchmark_ranking.py --base origin/main --markdown
```

For [ranking-related PRs](docs/contributing-ranking.md#automatic-pr-comparison), GitHub Actions posts the results and updates the same comment when you push. If your change falls outside the automatic checks, include the table yourself. Report how many more highly rated books reach the first eight, how many low-rated books appear alongside them and whether unfamiliar authors benefit. The [ranking contribution guide](docs/contributing-ranking.md) covers controls, uncertainty, independent confirmation and a copyable PR checklist. A gain on this reused sample alone cannot establish a better production default.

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

Please do not commit `.env` files, database files, API keys, webhook URLs, SMTP credentials, or generated secret keys. Use the sanitized demo catalog or redacted fixtures when adding examples. See [SECURITY.md](SECURITY.md) for vulnerability reports.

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

## Troubleshooting

### The web app shows a 503 page

The UI intentionally shows a retryable 503 page when the engine is unavailable. Start the engine first and confirm that `ENGINE_URL` points to the same host and port as uvicorn.

### The first run looks too quiet

The default local embedder is intentionally small and predictable. FastEmbed, Ollama, and remote providers may download a model or take longer during their first indexing pass. Check **Settings** and the engine terminal for progress.

### CSV, TSV, or Goodreads import is incomplete

Use a full CSV or TSV export from Goodreads, The StoryGraph, BookWyrm, Calibre, Open Library, OpenReads, or LibraryThing for historical data. The Goodreads RSS feed is designed for incremental refreshes of recent reads, not for reconstructing an entire library.

Goodreads, The StoryGraph, BookWyrm, Calibre, Open Library, OpenReads, and LibraryThing exports also store secondary co-authors on completed reads and `to-read` / `currently-reading` shelf items for co-author matching. Upgrading an existing database adds empty `additional_authors` columns without a backfill, so previously imported reads and shelves match no secondary co-authors until you re-import your library export (Goodreads RSS feeds only include the primary author). Because `candidates` has no `additional_authors` column, structured co-author matching is read/shelf-side only: a read with `additional_authors` hides a candidate credited to that co-author, whereas a single-author read only matches a co-authored candidate when both contributors appear in `candidates.author` or the records share a valid ISBN or verified work ID. Partial contributor overlap requires an exact/genre-edition title match (intentionally matching co-credited editions of the same title while requiring the full contributor set to match before applying omitted-subtitle prefix matching).

CSV and TSV historical imports (Goodreads, StoryGraph, BookWyrm, Calibre, Open Library, OpenReads, and LibraryThing) and manual historical imports contribute time-based read outcomes only when they include a valid completion date. Their import time is not treated as the date the book was read; current manual read marks still use their creation time when no date is supplied.

### Librarr works in Docker but not locally (or vice versa)

The URL must be reachable from the engine process, not just from your browser. Use `http://librarr:5050` between containers and `http://127.0.0.1:5050` when both services run on the host.

### The models.dev selector fails behind an outbound proxy

The optional `models.dev` catalog picker in **Settings** (`GET /api/llm/models`) fetches `https://models.dev/api.json` directly with `trust_env=False` and `follow_redirects=False`, matching Bookward's public source and catalog clients so ambient `HTTP_PROXY`, `HTTPS_PROXY`, `ALL_PROXY`, and `SSL_CERT_*` environment variables are ignored. In deployments that can reach the public internet only through an outbound HTTP proxy, loading the `models.dev` catalog returns `502`; enter the LLM reranker API URL and model ID directly in **Settings** instead.

## Automation and releases

Every push to `main` and every pull request runs frontend checks, engine tests, Python compilation, CodeQL analysis, dependency review, and both Docker builds with npm install scripts blocked via `.npmrc` and `--ignore-scripts`. Dependabot checks npm, Python, Docker, Docker Compose, and GitHub Actions dependencies weekly, and `npm test` fails if unreviewed Linux install scripts enter `package-lock.json`.

Pushing a tag matching `vMAJOR.MINOR.PATCH` runs the complete CI checks before publishing the Bookward and engine images to GitHub Container Registry as the version tag. Only the highest numeric release tag also publishes `latest`. Manual publishing must also select a version tag; branches cannot overwrite release images.
