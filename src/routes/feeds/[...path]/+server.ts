const env = process.env;
import type { RequestEvent } from "@sveltejs/kit";
import {
  SERVICE_AUTH_MISMATCH_CODE,
  isServiceAuthMismatchResponse,
  recordServiceAuthMismatchWarning,
  sanitizeEngineMessage,
  validateClientIpConfig,
} from "#lib/server/engine.js";
import { currentClientIp, resolveClientAddress } from "#lib/server/request-context.js";

const engineBase = (env.ENGINE_URL || "http://127.0.0.1:8000").replace(/\/$/, "");
const forwardedHeaders = ["accept", "if-modified-since", "if-none-match"];

function encodedFeedPath(path: string | undefined) {
  if (!path) return null;
  const decoded = path.replaceAll("\\", "/");
  const segments = decoded.split("/").filter((segment) => segment.length > 0);
  if (segments.length === 0) return null;
  if (segments.some((segment) => segment === "." || segment === "..")) return null;
  return segments.map((segment) => encodeURIComponent(segment)).join("/");
}

function baseFeedHeaders() {
  return new Headers({
    "cache-control": "private, no-store",
    "referrer-policy": "no-referrer",
  });
}

async function proxyFeed(event: RequestEvent) {
  const encodedPath = encodedFeedPath(event.params.path);
  if (encodedPath === null) {
    const headers = baseFeedHeaders();
    headers.set("content-type", "application/json");
    return new Response(JSON.stringify({ detail: "Invalid feed path" }), {
      status: 404,
      headers,
    });
  }

  const target = `${engineBase}/feeds/${encodedPath}${event.url.search}`;
  validateClientIpConfig(env);

  const headers = new Headers();
  for (const name of forwardedHeaders) {
    const value = event.request.headers.get(name);
    if (value) headers.set(name, value);
  }
  const serviceSecret = env.ENGINE_SERVICE_SECRET?.trim();
  if (serviceSecret) headers.set("x-bookward-service", serviceSecret);
  const clientIp = currentClientIp() ?? resolveClientAddress(event);
  if (clientIp) headers.set("x-bookward-client-ip", clientIp);

  let upstream: Response;
  try {
    upstream = await fetch(target, {
      method: event.request.method,
      headers,
      signal: AbortSignal.timeout(30_000),
    });
  } catch {
    const errorHeaders = baseFeedHeaders();
    errorHeaders.set("content-type", "application/json");
    return new Response(JSON.stringify({ detail: "Bookward feeds are unavailable" }), {
      status: 503,
      headers: errorHeaders,
    });
  }

  const responseHeaders = baseFeedHeaders();
  if (upstream.status === 304) {
    const etag = upstream.headers.get("etag");
    if (etag) responseHeaders.set("etag", etag);
    await upstream.body?.cancel().catch(() => {});
    return new Response(null, {
      status: 304,
      statusText: upstream.statusText || "Not Modified",
      headers: responseHeaders,
    });
  }

  if (!upstream.ok) {
    responseHeaders.set("content-type", "application/json");
    if (event.request.method === "HEAD") {
      const headerMismatch = isServiceAuthMismatchResponse(upstream.status, upstream.headers);
      if (headerMismatch) {
        recordServiceAuthMismatchWarning("Feed proxy");
      } else {
        for (const name of ["allow", "etag", "retry-after"]) {
          const value = upstream.headers.get(name);
          if (value) responseHeaders.set(name, value);
        }
      }
      await upstream.body?.cancel().catch(() => {});
      return new Response(null, {
        status: headerMismatch ? 503 : upstream.status,
        statusText: headerMismatch ? "Service Unavailable" : upstream.statusText,
        headers: responseHeaders,
      });
    }

    const rawBody = await upstream.text().catch(() => "");
    let parsedBody: unknown = undefined;
    let rawDetail: unknown = rawBody || undefined;
    if (rawBody.trim()) {
      try {
        parsedBody = JSON.parse(rawBody) as unknown;
        rawDetail =
          parsedBody && typeof parsedBody === "object" && "detail" in parsedBody
            ? (parsedBody as { detail?: unknown }).detail
            : parsedBody;
      } catch {
        rawDetail = rawBody;
      }
    }
    if (isServiceAuthMismatchResponse(upstream.status, upstream.headers, parsedBody)) {
      recordServiceAuthMismatchWarning("Feed proxy");
      return new Response(
        JSON.stringify({
          detail: "Bookward feeds are unavailable",
          code: SERVICE_AUTH_MISMATCH_CODE,
        }),
        {
          status: 503,
          statusText: "Service Unavailable",
          headers: responseHeaders,
        },
      );
    }
    for (const name of ["allow", "etag", "retry-after"]) {
      const value = upstream.headers.get(name);
      if (value) responseHeaders.set(name, value);
    }
    const sanitizedDetail = sanitizeEngineMessage(rawDetail, upstream.status);
    return new Response(JSON.stringify({ detail: sanitizedDetail }), {
      status: upstream.status,
      statusText: upstream.statusText,
      headers: responseHeaders,
    });
  }

  for (const name of ["content-type", "etag", "last-modified", "retry-after"]) {
    const value = upstream.headers.get(name);
    if (value) responseHeaders.set(name, value);
  }
  return new Response(event.request.method === "HEAD" ? null : upstream.body, {
    status: upstream.status,
    statusText: upstream.statusText,
    headers: responseHeaders,
  });
}

export const GET = proxyFeed;
export const HEAD = proxyFeed;
