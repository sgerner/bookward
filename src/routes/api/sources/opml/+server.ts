import type { RequestHandler } from "./$types";
import {
  ENGINE_UNAVAILABLE_MESSAGE,
  EngineError,
  SERVICE_AUTH_MISMATCH_CODE,
  SERVICE_AUTH_MISMATCH_MESSAGE,
  engineStatus,
  isServiceAuthMismatchResponse,
  recordServiceAuthMismatchWarning,
  sanitizeEngineMessage,
  validateClientIpConfig,
} from "#lib/server/engine.js";
import { currentClientIp, currentSessionToken } from "#lib/server/request-context.js";

const engineBase = (process.env.ENGINE_URL || "http://127.0.0.1:8000").replace(/\/$/, "");

export const GET: RequestHandler = async () => {
  validateClientIpConfig(process.env);
  const headers = new Headers({ accept: "application/xml" });
  const serviceSecret = process.env.ENGINE_SERVICE_SECRET?.trim();
  if (serviceSecret) {
    headers.set("x-bookward-service", serviceSecret);
  }
  const session = currentSessionToken();
  if (session) headers.set("x-bookward-session", session);
  const clientIp = currentClientIp();
  if (clientIp) headers.set("x-bookward-client-ip", clientIp);

  let upstream: Response;
  try {
    upstream = await fetch(`${engineBase}/api/sources/opml`, {
      headers,
      signal: AbortSignal.timeout(30_000),
    });
  } catch {
    return Response.json(
      { detail: ENGINE_UNAVAILABLE_MESSAGE, message: ENGINE_UNAVAILABLE_MESSAGE },
      { status: 503, headers: { "cache-control": "private, no-store" } },
    );
  }

  if (!upstream.ok) {
    const payload = (await upstream.json().catch(() => ({}))) as {
      detail?: unknown;
      code?: unknown;
    };
    if (isServiceAuthMismatchResponse(upstream.status, upstream.headers, payload)) {
      recordServiceAuthMismatchWarning("OPML export");
      return Response.json(
        {
          detail: SERVICE_AUTH_MISMATCH_MESSAGE,
          message: SERVICE_AUTH_MISMATCH_MESSAGE,
          code: SERVICE_AUTH_MISMATCH_CODE,
        },
        { status: 503, headers: { "cache-control": "private, no-store" } },
      );
    }
    const sanitized = sanitizeEngineMessage(payload.detail, upstream.status);
    const err = new EngineError(sanitized, upstream.status);
    return Response.json(
      { detail: err.message, message: err.message },
      { status: engineStatus(err), headers: { "cache-control": "private, no-store" } },
    );
  }

  const xml = await upstream.text();
  const disposition =
    upstream.headers.get("content-disposition") ||
    'attachment; filename="bookward-sources.opml"';
  return new Response(xml, {
    status: 200,
    headers: {
      "content-type": "application/xml; charset=utf-8",
      "content-disposition": disposition,
      "cache-control": "private, no-store",
    },
  });
};
