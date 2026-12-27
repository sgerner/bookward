import type { RequestHandler } from "./$types";
import {
  ENGINE_UNAVAILABLE_MESSAGE,
  EngineError,
  SERVICE_AUTH_MISMATCH_CODE,
  engineFetch,
  engineStatus,
} from "#lib/server/engine.js";

export const GET: RequestHandler = async ({ url }) => {
  const params = new URLSearchParams();
  const rawInclude = url?.searchParams?.get("include");
  if (rawInclude !== null) {
    params.set("include", rawInclude);
  }
  const rawScope = url?.searchParams?.get("scope");
  if (rawScope !== null) {
    params.set("scope", rawScope);
  }
  const rawAuthorFamiliarity = url?.searchParams?.get("author_familiarity");
  if (rawAuthorFamiliarity !== null) {
    params.set("author_familiarity", rawAuthorFamiliarity);
  }
  const query = params.toString();
  const target = query
    ? `/api/export/reading-calendar.ics?${query}`
    : "/api/export/reading-calendar.ics";

  let upstream: Response;
  try {
    upstream = await engineFetch(target, undefined, "text/calendar");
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

  const body = await upstream.text();
  const rawContentType = upstream.headers.get("content-type");
  const contentType =
    rawContentType && rawContentType.toLowerCase().includes("text/calendar")
      ? rawContentType
      : "text/calendar; charset=utf-8";
  const disposition =
    upstream.headers.get("content-disposition") ||
    'attachment; filename="bookward-reading-calendar.ics"';

  return new Response(body, {
    status: 200,
    headers: {
      "content-type": contentType,
      "content-disposition": disposition,
      "cache-control": "private, no-store",
    },
  });
};
