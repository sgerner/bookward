import type { RequestHandler } from "./$types";
import {
  ENGINE_UNAVAILABLE_MESSAGE,
  EngineError,
  SERVICE_AUTH_MISMATCH_CODE,
  engineFetch,
  engineStatus,
} from "#lib/server/engine.js";

export const GET: RequestHandler = async ({ url }) => {
  const rawFormat = url?.searchParams?.get("format") ?? "csv";
  const normalized = rawFormat.trim().toLowerCase();
  const isJson = normalized === "json";
  const isHtml = normalized === "html";
  const isMarkdownZip = normalized === "markdown_zip";
  const accept = isJson
    ? "application/json"
    : isHtml
      ? "text/html"
      : isMarkdownZip
        ? "application/zip"
        : "text/csv";
  const params = new URLSearchParams();
  params.set("format", rawFormat);
  for (const key of ["pkm_preset", "filename_pattern", "folder_layout"] as const) {
    const value = url?.searchParams?.get(key);
    if (value !== null) {
      params.set(key, value);
    }
  }
  const query = `?${params.toString()}`;

  let upstream: Response;
  try {
    upstream = await engineFetch(`/api/export/library${query}`, undefined, accept);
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

  const body = isMarkdownZip ? await upstream.arrayBuffer() : await upstream.text();
  const contentType =
    upstream.headers.get("content-type") ||
    (isJson
      ? "application/json; charset=utf-8"
      : isHtml
        ? "text/html; charset=utf-8"
        : isMarkdownZip
          ? "application/zip"
          : "text/csv; charset=utf-8");
  const disposition =
    upstream.headers.get("content-disposition") ||
    `attachment; filename="bookward-library.${isJson ? "json" : isHtml ? "html" : isMarkdownZip ? "zip" : "csv"}"`;

  return new Response(body, {
    status: 200,
    headers: {
      "content-type": contentType,
      "content-disposition": disposition,
      "cache-control": "private, no-store",
    },
  });
};
