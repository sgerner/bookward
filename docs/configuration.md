# Configuration reference

[Bookward](../README.md) · [All guides](README.md)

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
| `LLM_TASTE_ENABLED` | Defaults to `false`. With Claude scoring configured, use a [compact taste profile and relevant examples](llm-taste.md) for each profile. Enabling it can **charge for rescoring the entire candidate pool**. |
| `LLM_PAIRWISE_ENABLED` | Defaults to `false`. Replaces listwise reranking across the installation with [local Ollama comparisons of adjacent books](pairwise-reranking.md). Profiles without an eligible local reranker keep their base order at this step. |
| `EMBEDDING_ALLOWED_HOSTS` | Comma-separated private hostnames allowed to receive embedding requests; defaults to `ollama`. |
| `LIBRARR_ALLOWED_HOSTS` | Comma-separated private hostnames allowed to receive the Librarr API key. |
| `LLM_RERANK_ALLOWED_HOSTS` | Optional comma-separated local runtime hostnames explicitly opted in for LLM reranking (`AFTERWORD_LLM_RERANK_ALLOWED_HOSTS` for local engine runs; empty by default). If an API key is configured for an allowlisted `http://` host, the key is sent unencrypted over HTTP. |
| `ANTHROPIC_API_KEY` / `LLM_SCORING_MODEL` | Optional Claude predictions of ratings and saves, used as the main ranking signal; off until both are set. Every profile's rated titles, authors and ratings, and its suggestions' titles, authors, genres and descriptions with past saves and rejections, are sent to Anthropic. The key must belong to a single workspace. `claude-sonnet-5-6` is the tested model; `claude-opus-5-6` is also accepted. Each book is scored once and refreshed after 50 new ratings or 25 decisions; fewer than 25 waiting books are sent at most weekly. |
| `LLM_SCORING_MONTHLY_BUDGET_USD` | Hard monthly spending limit for those predictions, shared by all profiles; defaults to `10`. Ranking keeps using saved predictions when the limit is reached. |

The engine also persists source cadence and application settings in SQLite, so changes made in the UI survive restarts.
