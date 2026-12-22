import type { RequestHandler } from "./$types";
import type { MergeReadResponse } from "#lib/reading-history-duplicates.js";
import { engine, engineStatus } from "#lib/server/engine.js";

const mergeErrorMessage = (error: unknown) =>
  error instanceof Error
    ? error.message
    : "Duplicate books could not be merged.";

const ALLOWED_OVERRIDE_KEYS = new Set([
  "title",
  "author",
  "rating",
  "review",
  "review_dimensions",
  "page_count",
  "isbn",
  "book_format",
  "owned",
  "exclude_from_recommendations",
  "content_warnings",
  "narrator",
  "translator",
  "audio_minutes",
]);

export const POST: RequestHandler = async ({ request }) => {
  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return Response.json(
      { message: "Send a valid JSON request body." },
      { status: 400 },
    );
  }
  if (!body || typeof body !== "object" || Array.isArray(body)) {
    return Response.json(
      { message: "Send a valid JSON request body." },
      { status: 400 },
    );
  }

  const record = body as Record<string, unknown>;
  const keeperId = record.keeper_id;
  if (typeof keeperId !== "number" || !Number.isInteger(keeperId) || keeperId <= 0) {
    return Response.json(
      { message: "keeper_id must be a positive integer." },
      { status: 400 },
    );
  }

  const absorbedIds = record.absorbed_ids;
  if (
    !Array.isArray(absorbedIds) ||
    absorbedIds.length === 0 ||
    !absorbedIds.every(
      (id) => typeof id === "number" && Number.isInteger(id) && id > 0,
    )
  ) {
    return Response.json(
      { message: "absorbed_ids must be a non-empty array of positive integers." },
      { status: 400 },
    );
  }

  const forwardPayload: Record<string, unknown> = {
    keeper_id: keeperId,
    absorbed_ids: absorbedIds,
  };
  for (const key of ALLOWED_OVERRIDE_KEYS) {
    if (Object.prototype.hasOwnProperty.call(record, key)) {
      forwardPayload[key] = record[key];
    }
  }

  try {
    const result = await engine<MergeReadResponse>(
      "/api/reading-history/merge",
      {
        method: "POST",
        body: JSON.stringify(forwardPayload),
      },
    );
    return Response.json(result);
  } catch (error) {
    return Response.json(
      { message: mergeErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
