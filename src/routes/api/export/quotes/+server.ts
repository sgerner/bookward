import type { RequestHandler } from "./$types";
import {
  ENGINE_UNAVAILABLE_MESSAGE,
  EngineError,
  SERVICE_AUTH_MISMATCH_CODE,
  engineFetch,
  engineStatus,
} from "#lib/server/engine.js";
import {
  MAX_BOOK_QUOTE_TAG_LENGTH,
  QUOTE_TAG_LENGTH_MESSAGE,
  normalizeBookQuoteTag,
  parseBookQuoteExportFormat,
  parseBookQuoteReviewStateFilter,
} from "#lib/reading-history-quotes.js";

const NO_STORE_HEADERS = { "cache-control": "private, no-store" };

function badRequest(message: string): Response {
  return Response.json(
    { detail: message, message },
    { status: 400, headers: NO_STORE_HEADERS },
  );
}

export const GET: RequestHandler = async ({ url }) => {
  const rawFormat = url?.searchParams?.get("format") ?? "markdown";
  const parsedFormat = parseBookQuoteExportFormat(rawFormat);
  if (!parsedFormat.ok) {
    return badRequest(parsedFormat.message);
  }
  const format = parsedFormat.value;
  const isCsv = format === "csv";
  const accept = isCsv ? "text/csv" : "text/markdown";

  const params = new URLSearchParams();
  params.set("format", format);

  const q = url?.searchParams?.get("q");
  if (q !== null) {
    params.set("q", q);
  }

  const readIdParam = url?.searchParams?.get("read_id");
  if (readIdParam !== null && readIdParam.trim() !== "") {
    const trimmed = readIdParam.trim();
    if (!/^[1-9]\d*$/.test(trimmed)) {
      return badRequest("read_id must be a positive integer.");
    }
    const parsedReadId = Number(trimmed);
    if (!Number.isSafeInteger(parsedReadId) || parsedReadId <= 0) {
      return badRequest("read_id must be a positive integer.");
    }
    params.set("read_id", trimmed);
  }

  const tagParam = url?.searchParams?.get("tag");
  if (tagParam !== null && tagParam.trim() !== "") {
    const normalizedTag = normalizeBookQuoteTag(tagParam);
    if (normalizedTag.length > MAX_BOOK_QUOTE_TAG_LENGTH) {
      return badRequest(QUOTE_TAG_LENGTH_MESSAGE);
    }
    if (normalizedTag) {
      params.set("tag", normalizedTag);
    }
  }

  const reviewStateParam = url?.searchParams?.get("review_state");
  if (reviewStateParam !== null && reviewStateParam.trim() !== "") {
    const parsedReviewState = parseBookQuoteReviewStateFilter(reviewStateParam);
    if (!parsedReviewState.ok) {
      return badRequest(parsedReviewState.message);
    }
    if (parsedReviewState.value) {
      params.set("review_state", parsedReviewState.value);
    }
  }

  const query = `?${params.toString()}`;

  let upstream: Response;
  try {
    upstream = await engineFetch(`/api/export/quotes${query}`, undefined, accept);
  } catch (error) {
    if (error instanceof EngineError) {
      return Response.json(
        {
          detail: error.message,
          message: error.message,
          ...(error.code === SERVICE_AUTH_MISMATCH_CODE ? { code: error.code } : {}),
        },
        { status: engineStatus(error), headers: NO_STORE_HEADERS },
      );
    }
    return Response.json(
      { detail: ENGINE_UNAVAILABLE_MESSAGE, message: ENGINE_UNAVAILABLE_MESSAGE },
      { status: 503, headers: NO_STORE_HEADERS },
    );
  }

  const body = await upstream.text();
  const contentType =
    upstream.headers.get("content-type") ||
    (isCsv ? "text/csv; charset=utf-8" : "text/markdown; charset=utf-8");
  const disposition =
    upstream.headers.get("content-disposition") ||
    `attachment; filename="bookward-quotes.${isCsv ? "csv" : "md"}"`;

  return new Response(body, {
    status: 200,
    headers: {
      "content-type": contentType,
      "content-disposition": disposition,
      "cache-control": "private, no-store",
    },
  });
};
