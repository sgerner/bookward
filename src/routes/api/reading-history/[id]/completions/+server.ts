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

type CompletionMutationResponse = {
  completion: ReadCompletion;
  item: ReadingHistoryItem;
  job_id: string | null;
};

const createErrorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Readthrough could not be saved.";

export const POST: RequestHandler = async ({ params, request }) => {
  const parsedId = parseReadingHistoryId(params.id);
  if (!parsedId.ok) {
    return Response.json({ message: parsedId.message }, { status: 400 });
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
  const payload: {
    read_at?: string | null;
    rating?: number | null;
    review?: string;
    timezone?: string;
  } = {};

  if (Object.prototype.hasOwnProperty.call(record, "read_at")) {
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

  if (Object.prototype.hasOwnProperty.call(record, "rating")) {
    const parsedRating = parseStarRating(record.rating);
    if (!parsedRating.ok) {
      return Response.json({ message: parsedRating.message }, { status: 400 });
    }
    payload.rating = parsedRating.value;
  }

  if (Object.prototype.hasOwnProperty.call(record, "review")) {
    const parsedReview = parseReadReviewPayload(record.review);
    if (!parsedReview.ok) {
      return Response.json({ message: parsedReview.message }, { status: 400 });
    }
    payload.review = parsedReview.value;
  }

  if (timezone) payload.timezone = timezone;

  try {
    const created = await engine<CompletionMutationResponse>(
      `/api/reading-history/${parsedId.value}/completions`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
    );
    return Response.json(
      {
        completion: created.completion,
        item: created.item,
        job_id: created.job_id ?? null,
      },
      { status: 201 },
    );
  } catch (error) {
    return Response.json({ message: createErrorMessage(error) }, { status: engineStatus(error) });
  }
};
