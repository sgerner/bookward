import type { RequestHandler } from "./$types";
import {
  normalizeIanaTimeZone,
  parseReadAtUpdatePayload,
} from "#lib/reading-history-dates.js";
import {
  parseReadingHistoryId,
  parseStarRating,
} from "#lib/reading-history-ratings.js";
import { parseReadReviewPayload } from "#lib/reading-history-reviews.js";
import { engine, engineStatus } from "#lib/server/engine.js";
import type { ReadCompletion, ReadingHistoryItem } from "#lib/components/reader/types.js";

type CompletionUpdateResponse = {
  completion: ReadCompletion;
  item: ReadingHistoryItem;
  job_id: string | null;
};

type CompletionDeleteResponse = {
  deleted_id: number;
  item: ReadingHistoryItem;
  job_id: string | null;
};

const updateErrorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Readthrough could not be updated.";

const deleteErrorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Readthrough could not be deleted.";

export const PUT: RequestHandler = async ({ params, request }) => {
  const parsedReadId = parseReadingHistoryId(params.id);
  if (!parsedReadId.ok) {
    return Response.json({ message: parsedReadId.message }, { status: 400 });
  }
  const parsedCompletionId = parseReadingHistoryId(params.completionId);
  if (!parsedCompletionId.ok) {
    return Response.json({ message: parsedCompletionId.message }, { status: 400 });
  }

  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return Response.json({ message: "Send a valid JSON request body." }, { status: 400 });
  }
  if (!body || typeof body !== "object" || Array.isArray(body)) {
    return Response.json({ message: "Send a valid JSON request body." }, { status: 400 });
  }

  const record = body as Record<string, unknown>;
  const timezone = normalizeIanaTimeZone(record.timezone);
  const hasReadAt = Object.prototype.hasOwnProperty.call(record, "read_at");
  const hasRating = Object.prototype.hasOwnProperty.call(record, "rating");
  const hasReview = Object.prototype.hasOwnProperty.call(record, "review");

  if (!hasReadAt && !hasRating && !hasReview) {
    return Response.json(
      { message: "Provide read_at, rating, or review to update." },
      { status: 400 },
    );
  }

  const payload: {
    read_at?: string | null;
    rating?: number | null;
    review?: string;
    timezone?: string;
  } = {};

  if (hasReadAt) {
    const rawReadAt = record.read_at;
    if (rawReadAt === null || (typeof rawReadAt === "string" && rawReadAt.trim() === "")) {
      payload.read_at = null;
    } else {
      const parsedReadAt = parseReadAtUpdatePayload(rawReadAt, timezone);
      if (!parsedReadAt.ok) {
        return Response.json({ message: parsedReadAt.message }, { status: 400 });
      }
      payload.read_at = parsedReadAt.value;
    }
  }

  if (hasRating) {
    const parsedRating = parseStarRating(record.rating);
    if (!parsedRating.ok) {
      return Response.json({ message: parsedRating.message }, { status: 400 });
    }
    payload.rating = parsedRating.value;
  }

  if (hasReview) {
    const parsedReview = parseReadReviewPayload(record.review);
    if (!parsedReview.ok) {
      return Response.json({ message: parsedReview.message }, { status: 400 });
    }
    payload.review = parsedReview.value;
  }

  if (timezone) payload.timezone = timezone;

  try {
    const updated = await engine<CompletionUpdateResponse>(
      `/api/reading-history/${parsedReadId.value}/completions/${parsedCompletionId.value}`,
      {
        method: "PUT",
        body: JSON.stringify(payload),
      },
    );
    return Response.json({
      completion: updated.completion,
      item: updated.item,
      job_id: updated.job_id ?? null,
    });
  } catch (error) {
    return Response.json({ message: updateErrorMessage(error) }, { status: engineStatus(error) });
  }
};

export const DELETE: RequestHandler = async ({ params }) => {
  const parsedReadId = parseReadingHistoryId(params.id);
  if (!parsedReadId.ok) {
    return Response.json({ message: parsedReadId.message }, { status: 400 });
  }
  const parsedCompletionId = parseReadingHistoryId(params.completionId);
  if (!parsedCompletionId.ok) {
    return Response.json({ message: parsedCompletionId.message }, { status: 400 });
  }

  try {
    const deleted = await engine<CompletionDeleteResponse>(
      `/api/reading-history/${parsedReadId.value}/completions/${parsedCompletionId.value}`,
      {
        method: "DELETE",
      },
    );
    return Response.json({
      deleted_id: deleted.deleted_id,
      item: deleted.item,
      job_id: deleted.job_id ?? null,
    });
  } catch (error) {
    return Response.json({ message: deleteErrorMessage(error) }, { status: engineStatus(error) });
  }
};
