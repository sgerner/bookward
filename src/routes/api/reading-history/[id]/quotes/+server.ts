import type { RequestHandler } from "./$types";
import { parseReadingHistoryId } from "#lib/reading-history-ratings.js";
import {
  parseBookQuoteLocation,
  parseBookQuoteNote,
  parseBookQuoteTags,
  parseBookQuoteText,
} from "#lib/reading-history-quotes.js";
import { engine, engineStatus } from "#lib/server/engine.js";
import type { BookQuote } from "#lib/components/reader/types.js";

type QuotesListResponse = {
  quotes: BookQuote[];
  quote_count: number;
};

type QuoteCreateResponse = {
  quote: BookQuote;
  quotes: BookQuote[];
  quote_count: number;
};

const listErrorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Quotes could not be loaded.";

const createErrorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Quote could not be saved.";

export const GET: RequestHandler = async ({ params }) => {
  const parsedId = parseReadingHistoryId(params.id);
  if (!parsedId.ok) {
    return Response.json({ message: parsedId.message }, { status: 400 });
  }

  try {
    const result = await engine<QuotesListResponse>(
      `/api/reading-history/${parsedId.value}/quotes`,
    );
    return Response.json({
      quotes: result.quotes ?? [],
      quote_count: result.quote_count ?? (result.quotes?.length ?? 0),
    });
  } catch (error) {
    return Response.json(
      { message: listErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};

export const POST: RequestHandler = async ({ params, request }) => {
  const parsedId = parseReadingHistoryId(params.id);
  if (!parsedId.ok) {
    return Response.json({ message: parsedId.message }, { status: 400 });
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
  const parsedText = parseBookQuoteText(record.quote_text);
  if (!parsedText.ok) {
    return Response.json({ message: parsedText.message }, { status: 400 });
  }

  const parsedNote = parseBookQuoteNote(record.note);
  if (!parsedNote.ok) {
    return Response.json({ message: parsedNote.message }, { status: 400 });
  }

  const parsedLocation = parseBookQuoteLocation(
    record.location_type,
    record.location_value,
  );
  if (!parsedLocation.ok) {
    return Response.json({ message: parsedLocation.message }, { status: 400 });
  }

  const hasTags = Object.prototype.hasOwnProperty.call(record, "tags");
  let parsedTagsValue: string[] | undefined;
  if (hasTags) {
    const parsedTags = parseBookQuoteTags(record.tags);
    if (!parsedTags.ok) {
      return Response.json({ message: parsedTags.message }, { status: 400 });
    }
    parsedTagsValue = parsedTags.value;
  }

  const requestBody: Record<string, unknown> = {
    quote_text: parsedText.value,
    location_type: parsedLocation.location_type,
    location_value: parsedLocation.location_value,
    note: parsedNote.value,
  };
  if (hasTags) {
    requestBody.tags = parsedTagsValue ?? [];
  }

  try {
    const created = await engine<QuoteCreateResponse>(
      `/api/reading-history/${parsedId.value}/quotes`,
      {
        method: "POST",
        body: JSON.stringify(requestBody),
      },
    );
    return Response.json(
      {
        quote: created.quote,
        quotes: created.quotes ?? [],
        quote_count: created.quote_count ?? (created.quotes?.length ?? 0),
      },
      { status: 201 },
    );
  } catch (error) {
    return Response.json(
      { message: createErrorMessage(error) },
      { status: engineStatus(error) },
    );
  }
};
