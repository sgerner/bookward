# Running Bookward with Docker

[Bookward](../README.md) · [All guides](README.md)

For a first install on your computer, start with the [local instructions](../README.md#install-with-docker). This guide assumes you are in the Bookward folder with a copy of `.env.example` named `.env`. See the [configuration reference](configuration.md) for the full list of settings.

[Network](#network-address) · [Backups](#backups-and-recovery) · [Accounts](#accounts-and-single-sign-on) · [Models](#optional-embedding-models)

## Network address

Set `ORIGIN` and `AFTERWORD_PUBLIC_URL` to the exact URL readers will open (`.env.example` defaults both to `http://127.0.0.1:3000` for local HTTP runs). Plain-HTTP deployments (local or LAN without TLS) **must** set an explicit `http://...` `ORIGIN`; when both `ORIGIN` and `PROTOCOL_HEADER` are blank or unset, Bookward defaults to `https` with the request `Host` header for TLS-terminating reverse proxies (so `http://` mutation `Origin` headers are rejected with `403`).

## Reverse proxies

Behind a reverse proxy that forwards scheme and host headers, you can leave `ORIGIN` blank and set `PROTOCOL_HEADER=x-forwarded-proto` and `HOST_HEADER=x-forwarded-host`, **only** if the proxy strips or overwrites client-supplied copies of those headers and the web container port is not directly reachable by clients (a client reaching the port directly could send `x-forwarded-proto: http` and strip `Secure` from login and OIDC cookies). `ORIGIN`, `PROTOCOL_HEADER`, and `HOST_HEADER` are resolved strictly at runtime on the web container (`Dockerfile` `ARG ORIGIN` and `vite.config.ts` `paths.origin` build-time baking were removed — a breaking change if you previously passed `--build-arg ORIGIN=...` without setting runtime `ORIGIN`), so restart with `docker compose up -d` after changing them (no image rebuild needed).

## Service secret and sign-in limits

Generate a private service secret with `openssl rand -hex 32` and set `ENGINE_SERVICE_SECRET`; this protects private engine routes from other containers on the Docker network and lets the engine trust forwarded client IPs (`x-bookward-client-ip`) from the web server. **Security note:** in the default `compose.yaml` configuration (both `ADDRESS_HEADER` and `ENGINE_SERVICE_SECRET` unset), **everyone shares ONE sign-in lockout bucket** (the web container's peer IP), so 10 failed password guesses for an account (such as `admin`) from anywhere lock that account for everyone for 15 minutes, repeatably.

Set `ENGINE_SERVICE_SECRET` to isolate direct socket peers, and behind a reverse proxy set **both** `ENGINE_SERVICE_SECRET` and `ADDRESS_HEADER` (for example `x-forwarded-for`) plus `XFF_DEPTH` so sign-in rate limiting isolates each visitor IP; setting `ADDRESS_HEADER` without `ENGINE_SERVICE_SECRET` fails closed at startup.

The default `BIND_ADDRESS=127.0.0.1` keeps the service local.

If `AFTERWORD_AUTH_PASSWORD` is already configured on an existing install, its username and password become the first administrator account on upgrade.

For a new install, the first person to complete setup at `/login` becomes the administrator.

~~~
docker compose up --build -d
~~~

## Updating Bookward

1. [Back up your library and encryption key](#backups-and-recovery). Keep a copy of your private `.env` file.
2. In the original folder, run `git pull --ff-only` if you cloned with Git. For a ZIP install, extract the new version separately and copy its contents into the original folder. Keep your `.env` and the folder name so Compose can find your existing volumes.
3. Run `docker compose up --build -d --wait`. Sign in and check your library. If Bookward asks you to create a first account again, check the Compose project name and volumes before proceeding.

## Stopping Bookward

Open <http://127.0.0.1:3000>. Bookward stores the identity registry, each profile's SQLite database, and the generated encryption key in the `afterword-data` volume. Stop the stack with:

~~~
docker compose down
~~~

## Backups and recovery

Bookward creates an online backup for each active profile every 24 hours and keeps the latest 7 profile snapshots in the separate `afterword-backups` Docker volume.

It also backs up the account registry under `auth-registry/`.

Each profile snapshot has a matching generated-key recovery file beside it; both files are owner-only in private directories.

Settings shows the current profile's last successful backup, lets that profile create a snapshot, and restores only that profile after you type `RESTORE`.

Restore makes an extra safety snapshot first.

Configure `BACKUP_INTERVAL_HOURS=0` to disable scheduled snapshots; `BACKUP_RETENTION_COUNT` changes how many scheduled or manual snapshots are kept.

Set `BACKUP_DIR` only to a directory mounted persistently into the engine container.

For disaster recovery, preserve the `afterword-backups` volume separately from `afterword-data`; `docker compose down -v` removes both.

Profile snapshots include that profile's data and encrypted integration credentials. If Bookward starts on a missing data volume while snapshots already exist in `afterword-backups`, or rolls back an interrupted restore, it places a persistent recovery hold on that profile database or account registry, pausing scheduled snapshots and retention pruning—even across restores and confirmed manual backups—until a host operator inspects holds with `docker compose exec engine python -m afterword_engine.auth_admin holds` and explicitly releases the hold with `docker compose exec engine python -m afterword_engine.auth_admin release-hold <profile-id|auth> --confirm`.

### Sign-in recovery

To clear a rate-limited sign-in lockout without restoring a snapshot, open **Manage accounts** and select **Unlock**, or run `docker compose exec engine python -m afterword_engine.auth_admin unlock <username>` (pass `--ip <ip-or-/24-or-/48-cidr>` to target a specific client address or logged subnet, `--sessions` to clear only `/account` session confirmation lockouts, or `--all` to clear every active lockout).

If a sole administrator forgets their local password, a host operator can set a temporary password (revoking active browser sessions and personal API tokens, clearing sign-in lockouts, and requiring a password change on next sign-in) with `docker compose exec engine python -m afterword_engine.auth_admin reset-password <username> --confirm` (interactive masked prompt, or pass `--password-stdin` to read from stdin, for example `openssl rand -base64 18 | docker compose exec -T engine python -m afterword_engine.auth_admin reset-password <username> --confirm --password-stdin`, then share that password through a secure channel; plaintext password flags are not accepted and SSO-only accounts without a local username are rejected).

### Interrupted restores

If an interrupted profile restore cannot automatically roll back to its safety snapshot, **Manage accounts** surfaces the fenced profile ID and a host operator can inspect or unfence it via CLI with `docker compose exec engine python -m afterword_engine.auth_admin fenced` and `docker compose exec engine python -m afterword_engine.auth_admin clear-journal <profile-id> --confirm`.

### Account registry

The shared identity registry also has a separate operator disaster-recovery command. Stop the engine before restoring it: `docker compose run --rm engine python -m afterword_engine.auth_admin list`, then `docker compose run --rm engine python -m afterword_engine.auth_admin restore <snapshot-id> --confirm`. Restore refuses to run while the engine holds its process lock, revokes all restored sessions and API tokens, preserves newer live profile databases, keys, backups, and interrupted-restore journals on disk, and scrubs accounts marked as deleted; users sign in again and integrations need new tokens.

### Encryption keys

When Bookward generated the Fernet key, the private backup volume keeps a matching `secret.key` recovery file for each profile snapshot; restoring a snapshot restores that profile's generated key without touching the dedicated `auth_registry.secret.key` signing key (and if `AFTERWORD_SECRET_KEY` was configured later, Bookward still accepts a valid snapshot `.secret.key` sidecar and re-seals restored integration secrets under the active profile key).

If you set `AFTERWORD_SECRET_KEY` yourself, generate a valid 32-byte urlsafe base64 Fernet key with `openssl rand -base64 32 | tr '+/' '-_'`: Bookward uses the raw key for the shared auth registry and `legacy` profile, derives isolated `HKDF-SHA256` Fernet keys per secondary profile, and atomically migrates (while keeping read/restore compatibility fallbacks for) pre-HKDF `AFTERWORD_SECRET_KEY` ciphertexts and pre-existing `.secret.key` files.

That root key value is not copied into backups and must be restored from your deployment's secret store.

Snapshot and key files never appear in browser responses.

Keep both Docker volumes or copy the private backup directory to secure storage outside the host.

## Verify published container images

Tagged releases publish multi-platform container images (`linux/amd64`, `linux/arm64`) to GitHub Container Registry with signed Sigstore-backed SLSA build provenance attestations. With the [GitHub CLI](https://cli.github.com/), you can verify that either image tag or digest was built by the official Bookward release workflow before deploying it:

~~~bash
gh attestation verify oci://ghcr.io/sgerner/bookward:vX.Y.Z --repo sgerner/bookward
gh attestation verify oci://ghcr.io/sgerner/bookward-engine:vX.Y.Z --repo sgerner/bookward
~~~

You can also pass an immutable digest (`oci://ghcr.io/sgerner/bookward@sha256:<digest>` or `oci://ghcr.io/sgerner/bookward-engine@sha256:<digest>`) in place of the `:vX.Y.Z` tag.

## Accounts and single sign-on

The first administrator can create accounts at **Manage accounts**.

Each account owns one profile, which Bookward opens automatically after sign-in; there is no profile-selection step.

A password is a way to authenticate an account, not a profile identifier.

New accounts receive a temporary password set by the administrator and must change it on first sign-in.

Signed-in readers can update or clear their display name immediately under **Account** without ending sessions, rename their local username after password or recent-SSO step-up verification (rotating browser sessions while keeping reading history and personal `bkw_` API tokens intact), and link an OpenID Connect identity; enrolling a local username on an SSO-provisioned account automatically replaces the default `'SSO user'` placeholder label while preserving custom OIDC names, and later SSO sign-ins resolve that identity to the same account and profile.

Matching email addresses never link accounts automatically.

Readers can also reset their reading history, curation feedback, derived scores, and decision evidence with **Reset reading history** (`RESET`), disconnecting automatic Goodreads RSS polling and queueing fresh recommendations while keeping their Shortlist, login account, configured sources, and profile backup restore points, or permanently erase their account, sessions, API tokens, profile database, generated key, and profile snapshots (scrubbing older `auth-registry/` snapshots) with **Delete account** (`DELETE`) under **Account**, as long as the installation retains at least one active administrator.

Administrators can switch accounts between `user` and `admin` roles (with step-up verification and typed demotion confirmation), reversibly disable/re-enable, or permanently delete other accounts (with password re-authentication and typed username confirmation) from **Manage accounts**, and host operators can promote or demote accounts via `docker compose exec engine python -m afterword_engine.auth_admin set-role <username> <user|admin> --confirm` while retaining at least one active administrator; scheduled backups prune expired snapshots for disabled profiles.

Each profile has its own data store. Candidate pools and discovery decisions, read history, shortlists, sources, recommendations and learning history, jobs, API tokens, and integration settings stay with that profile. Signing in to another account opens its separate data. Embeddings are also stored per profile today, so the same book may be embedded more than once.

Configure one OpenID Connect provider with `OIDC_ISSUER`, `OIDC_CLIENT_ID`, and `OIDC_CLIENT_SECRET`. `OIDC_REDIRECT_URI` is optional; when omitted, Bookward uses `{AFTERWORD_PUBLIC_URL}/auth/oidc/callback` (and requires `https://` whenever `OIDC_ISSUER` uses `https://`; plain `http://localhost`, `http://127.0.0.1`, or `http://[::1]` callbacks are allowed when `OIDC_ISSUER` uses loopback or allowlisted HTTP.

With an HTTP issuer, non-loopback HTTP callbacks also require the callback hostname in `OIDC_ALLOWED_HOSTS`).

To connect to a private or Docker HTTP provider (such as `http://keycloak:8080`), list its hostname in `OIDC_ALLOWED_HOSTS` (or `AFTERWORD_OIDC_ALLOWED_HOSTS` for local non-Compose runs).

Set `OIDC_AUTO_PROVISION=true` only when every authenticated identity from the configured issuer should receive a profile automatically.

Automatically provisioned identities receive regular reader accounts with new profiles; OIDC does not automatically create administrators.

The default is `false`, so SSO identities must first be linked to an existing account.

SSO uses authorization code flow with PKCE and validates issuer, audience, signature, state, nonce, and redirect configuration.

Set `OIDC_AUTO_LOGIN=true` to send unauthenticated visitors directly to the configured SSO provider instead of showing the Bookward login form first. After sign-out, Bookward shows the login form without immediately signing the same browser back in. Use `/login?manual=1` to open the local login form directly; `OIDC_AUTO_LOGIN` defaults to `false`.

Candidate pools, reads, shortlists, sources, learning history, jobs, API tokens, and integration settings are stored in separate SQLite files per profile. Bookward currently keeps embeddings inside each profile database; this spends more disk and compute while preserving the same isolation boundary.

## Optional embedding models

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

## Librarr networking

If Librarr runs in another container, put both services on the same Docker network, allow its hostname through `LIBRARR_ALLOWED_HOSTS`, and use its internal URL (usually `http://librarr:5050`) in **Settings**.
