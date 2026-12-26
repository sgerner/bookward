import type { RequestHandler } from "./$types";
import { parseReadingHistoryId } from "#lib/reading-history-ratings.js";
import {
  parseBookQuoteLocation,
  parseBookQuoteNote,
  parseBookQuoteReviewState,
  parseBookQuoteTags,
  parseBookQuoteText,
} from "#lib/reading-history-quotes.js";
import { engine, engineStatus } from "#lib/server/engine.js";
import type { BookQuote } from "#lib/components/reader/types.js";

type QuoteUpdateResponse = {
  quote: BookQuote;
  quotes: BookQuote[];
  quote_count: number;
};

type QuoteDeleteResponse = {
  deleted_id: number;
  quotes: BookQuote[];
  quote_count: number;
};

const updateErrorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Quote could not be updated.";

const deleteErrorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Quote could not be deleted.";

export const PUT: RequestHandler = async ({ params, request }) => {
  const parsedReadId = parseReadingHistoryId(params.id);
  if (!parsedReadId.ok) {
    return Response.json({ message: parsedReadId.message }, { status: 400 });
  }
  const parsedQuoteId = parseReadingHistoryId(params.quoteId);
  if (!parsedQuoteId.ok) {
    return Response.json({ message: parsedQuoteId.message }, { status: 400 });
  }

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
  const hasQuoteText = Object.prototype.hasOwnProperty.call(
    record,
    "quote_text",
  );
  const hasLocationType = Object.prototype.hasOwnProperty.call(
    record,
    "location_type",
  );
  const hasLocationValue = Object.prototype.hasOwnProperty.call(
    record,
    "location_value",
  );
  const hasNote = Object.prototype.hasOwnProperty.call(record, "note");
  const hasTags = Object.prototype.hasOwnProperty.call(record, "tags");
  const hasReviewState = Object.prototype.hasOwnProperty.call(
    record,
    "review_state",
  );

  if (
    !hasQuoteText &&
    !hasLocationType &&
    !hasLocationValue &&
    !hasNote &&
    !hasTags &&
    !hasReviewState
  ) {
    return Response.json(
      {
        message:
          "Provide quote_text, location_type, location_value, note, tags, or review_state to update.",
      },
      { status: 400 },
    );
  }

  const payload: Record<string, unknown> = {};

  if (hasQuoteText) {
    const parsedText = parseBookQuoteText(record.quote_text);
    if (!parsedText.ok) {
      return Response.json({ message: parsedText.message }, { status: 400 });
    }
    payload.quote_text = parsedText.value;
  }

  if (hasNote) {
    const parsedNote = parseBookQuoteNote(record.note);
    if (!parsedNote.ok) {
      return Response.json({ message: parsedNote.message }, { status: 400 });
    }
    payload.note = parsedNote.value;
  }

  if (hasTags) {
    const parsedTags = parseBookQuoteTags(record.tags);
    if (!parsedTags.ok) {
      return Response.json({ message: parsedTags.message }, { status: 400 });
    }
    payload.tags = parsedTags.value;
  }

  if (hasReviewState) {
    const parsedReviewState = parseBookQuoteReviewState(record.review_state);
    if (!parsedReviewState.ok) {
      return Response.json(
        { message: parsedReviewState.message },
        { status: 400 },
      );
    }
    payload.review_state = parsedReviewState.value;
  }

  if (hasLocationType && hasLocationValue) {
    const parsedLocation = parseBookQuoteLocation(
      record.location_type,
      record.location_value,
    );
    if (!parsedLocation.ok) {
      return Response.json({ message: parsedLocation.message }, { status: 400 });
    }
    payload.location_type = parsedLocation.location_type;
    payload.location_value = parsedLocation.location_value;
  } else if (hasLocationType) {
    if (
      record.location_type === null ||
      (typeof record.location_type === "string" &&
        record.location_type.trim() === "")
    ) {
      payload.location_type = null;
      payload.location_value = null;
    } else {
      payload.location_type = record.location_type;
    }
  } else if (hasLocationValue) {
    payload.location_value = record.location_value;
  }

  try {
    const updated = await engine<QuoteUpdateResponse>(
      `/api/reading-history/${parsedReadId.value}/quotes/${parsedQuoteId.value}`,
      {
        method: "PUT",
        body: JSON.stringify(payload),
      },
    );
    return Response.json({
      quote: updated.quote,
      quotes: updated.quotes ?? [],
      quote_count: updated.quote_count ?? (updated.quotes?.length ?? 0),
    });
  } catch (error) {
    return Response.json(
      { message: updateErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};

export const DELETE: RequestHandler = async ({ params }) => {
  const parsedReadId = parseReadingHistoryId(params.id);
  if (!parsedReadId.ok) {
    return Response.json({ message: parsedReadId.message }, { status: 400 });
  }
  const parsedQuoteId = parseReadingHistoryId(params.quoteId);
  if (!parsedQuoteId.ok) {
    return Response.json({ message: parsedQuoteId.message }, { status: 400 });
  }

  try {
    const deleted = await engine<QuoteDeleteResponse>(
      `/api/reading-history/${parsedReadId.value}/quotes/${parsedQuoteId.value}`,
      {
        method: "DELETE",
      },
    );
    return Response.json({
      deleted_id: deleted.deleted_id,
      quotes: deleted.quotes ?? [],
      quote_count: deleted.quote_count ?? (deleted.quotes?.length ?? 0),
    });
  } catch (error) {
    return Response.json(
      { message: deleteErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
