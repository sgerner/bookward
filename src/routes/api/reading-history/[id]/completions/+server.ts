import type { RequestHandler } from "./$types";
import { parseAudioMinutesPayload } from "#lib/audio-duration.js";
import { parseBookFormatPayload, type BookFormat } from "#lib/book-format.js";
import {
  normalizeIanaTimeZone,
  parseReadAtUpdatePayload,
} from "#lib/reading-history-dates.js";
import { parseContributorCreditPayload } from "#lib/reading-history-metadata.js";
import {
  parseReadingHistoryId,
  parseStarRating,
} from "#lib/reading-history-ratings.js";
import { parseReadReviewPayload } from "#lib/reading-history-reviews.js";
import {
  parseReviewDimensionsPayload,
  type ReviewDimensions,
} from "#lib/review-dimensions.js";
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
    book_format?: BookFormat | null;
    narrator?: string | null;
    audio_minutes?: number | null;
    review_dimensions?: ReviewDimensions | null;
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

  if (Object.prototype.hasOwnProperty.call(record, "book_format")) {
    const parsedFormat = parseBookFormatPayload(record.book_format);
    if (!parsedFormat.ok) {
      return Response.json({ message: parsedFormat.message }, { status: 400 });
    }
    payload.book_format = parsedFormat.value;
  }

  if (Object.prototype.hasOwnProperty.call(record, "narrator")) {
    const parsedNarrator = parseContributorCreditPayload(record.narrator, "narrator");
    if (!parsedNarrator.ok) {
      return Response.json({ message: parsedNarrator.message }, { status: 400 });
    }
    payload.narrator = parsedNarrator.value;
  }

  if (Object.prototype.hasOwnProperty.call(record, "audio_minutes")) {
    const parsedAudio = parseAudioMinutesPayload(record.audio_minutes);
    if (!parsedAudio.ok) {
      return Response.json({ message: parsedAudio.message }, { status: 400 });
    }
    payload.audio_minutes = parsedAudio.value;
  }

  if (Object.prototype.hasOwnProperty.call(record, "review_dimensions")) {
    if (record.review_dimensions === null) {
      payload.review_dimensions = null;
    } else {
      const parsedDimensions = parseReviewDimensionsPayload(record.review_dimensions);
      if (!parsedDimensions.ok) {
        return Response.json({ message: parsedDimensions.message }, { status: 400 });
      }
      payload.review_dimensions = parsedDimensions.value;
    }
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
