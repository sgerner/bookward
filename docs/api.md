# API and Atom feeds

[Bookward](../README.md) · [All guides](README.md)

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
