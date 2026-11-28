import type { RequestHandler } from "./$types";
import {
  normalizeIanaTimeZone,
  parseReadAtUpdatePayload,
} from "#lib/reading-history-dates.js";
import {
  RATING_VALIDATION_MESSAGE,
  parseReadingHistoryId,
  parseWholeStarRating,
} from "#lib/reading-history-ratings.js";
import { engine, engineStatus } from "#lib/server/engine.js";

type ReadingHistoryRatingResponse = {
  id: number;
  title: string;
  author: string;
  rating: number | null;
  read_at: string | null;
  source: string;
  created_at: string;
  job_id: string | null;
};

const updateErrorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Reading history could not be saved.";

export const PUT: RequestHandler = async ({ params, request }) => {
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
  const hasRating = Object.prototype.hasOwnProperty.call(record, "rating");
  const hasReadAt = Object.prototype.hasOwnProperty.call(record, "read_at");
  if (!hasRating && !hasReadAt) {
    return Response.json({ message: RATING_VALIDATION_MESSAGE }, { status: 400 });
  }

  const payload: { rating?: number | null; read_at?: string | null; timezone?: string } = {};
  if (hasRating) {
    const parsedRating = parseWholeStarRating(record.rating);
    if (!parsedRating.ok) {
      return Response.json({ message: parsedRating.message }, { status: 400 });
    }
    payload.rating = parsedRating.value;
  }
  if (hasReadAt) {
    const callerTimezone = normalizeIanaTimeZone(record.timezone);
    const parsedReadAt = parseReadAtUpdatePayload(record.read_at, callerTimezone);
    if (!parsedReadAt.ok) {
      return Response.json({ message: parsedReadAt.message }, { status: 400 });
    }
    payload.read_at = parsedReadAt.value;
    if (callerTimezone && parsedReadAt.value !== null) {
      payload.timezone = callerTimezone;
    }
  }

  try {
    const updated = await engine<ReadingHistoryRatingResponse>(
      `/api/reading-history/${parsedId.value}`,
      {
        method: "PUT",
        body: JSON.stringify(payload),
      },
    );
    const { job_id = null, ...item } = updated;
    return Response.json({ item, job_id });
  } catch (error) {
    return Response.json({ message: updateErrorMessage(error) }, { status: engineStatus(error) });
  }
};
