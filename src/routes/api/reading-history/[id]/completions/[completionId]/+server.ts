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
  const hasBookFormat = Object.prototype.hasOwnProperty.call(record, "book_format");
  const hasNarrator = Object.prototype.hasOwnProperty.call(record, "narrator");
  const hasAudioMinutes = Object.prototype.hasOwnProperty.call(record, "audio_minutes");
  const hasReviewDimensions = Object.prototype.hasOwnProperty.call(
    record,
    "review_dimensions",
  );

  if (
    !hasReadAt &&
    !hasRating &&
    !hasReview &&
    !hasBookFormat &&
    !hasNarrator &&
    !hasAudioMinutes &&
    !hasReviewDimensions
  ) {
    return Response.json(
      {
        message:
          "Provide read_at, rating, review, book_format, narrator, audio_minutes, or review_dimensions to update.",
      },
      { status: 400 },
    );
  }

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

  if (hasBookFormat) {
    const parsedFormat = parseBookFormatPayload(record.book_format);
    if (!parsedFormat.ok) {
      return Response.json({ message: parsedFormat.message }, { status: 400 });
    }
    payload.book_format = parsedFormat.value;
  }

  if (hasNarrator) {
    const parsedNarrator = parseContributorCreditPayload(record.narrator, "narrator");
    if (!parsedNarrator.ok) {
      return Response.json({ message: parsedNarrator.message }, { status: 400 });
    }
    payload.narrator = parsedNarrator.value;
  }

  if (hasAudioMinutes) {
    const parsedAudio = parseAudioMinutesPayload(record.audio_minutes);
    if (!parsedAudio.ok) {
      return Response.json({ message: parsedAudio.message }, { status: 400 });
    }
    payload.audio_minutes = parsedAudio.value;
  }

  if (hasReviewDimensions) {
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
