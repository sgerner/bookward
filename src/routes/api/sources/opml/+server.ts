import type { RequestHandler } from "./$types";
import {
  ENGINE_UNAVAILABLE_MESSAGE,
  EngineError,
  SERVICE_AUTH_MISMATCH_CODE,
  engineFetch,
  engineStatus,
} from "#lib/server/engine.js";

export const GET: RequestHandler = async () => {
  let upstream: Response;
  try {
    upstream = await engineFetch("/api/sources/opml", undefined, "application/xml");
  } catch (error) {
    if (error instanceof EngineError) {
      return Response.json(
        {
          detail: error.message,
          message: error.message,
          ...(error.code === SERVICE_AUTH_MISMATCH_CODE ? { code: error.code } : {}),
        },
        { status: engineStatus(error), headers: { "cache-control": "private, no-store" } },
      );
    }
    return Response.json(
      { detail: ENGINE_UNAVAILABLE_MESSAGE, message: ENGINE_UNAVAILABLE_MESSAGE },
      { status: 503, headers: { "cache-control": "private, no-store" } },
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
